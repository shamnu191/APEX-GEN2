"""Source-owned shipment destination and signed receiving coordination.

Every write uses the current Life transaction. Healthcare operations are durable
commands in the existing signed outbox; no Healthcare session is opened here.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.models import User
from SIERRA_LIFE.app.core.security import module_permissions
from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.independent.models import IntercompanyMapping, LifeIdentity
from SIERRA_LIFE.app.modules.items.models import Item, MeasurementUnit
from SIERRA_LIFE.app.modules.suppliers.models import Supplier
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import exact_qty
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder
from .models import (SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_RECEIVED_WAREHOUSE, Shipment, ShipmentLine, ShipmentLineBatch,
    ShipmentArrivalRoute, ShipmentReceiptAcknowledgement)
from .services import ShipmentValidationError, _add_activity

DESTINATIONS = {"life", "healthcare"}
LOCKED_MESSAGE = "Arrival Location cannot be changed because warehouse arrival has already been confirmed."


def _id(value, label, *, zero=False):
    try:
        return exact_qty(value, label, positive=not zero)
    except ValueError as exc:
        raise ShipmentValidationError(str(exc)) from None


def _destination(value):
    destination = str(value or "").strip().lower()
    if destination not in DESTINATIONS:
        raise ShipmentValidationError("Select Arrival Location: Sierra Life Warehouse or Sierra Healthcare Warehouse.")
    return destination


def _actor(actor_id, *, edit=False):
    actor = db.session.get(User, _id(actor_id, "User ID"))
    if not actor or not actor.is_active or getattr(actor, "access_status", "ACTIVE") != "ACTIVE":
        raise PermissionError("Shipment access is not authorized.")
    permission = module_permissions(actor, "procurement_upcoming_shipments")
    if not getattr(permission, "edit" if edit else "view"):
        raise PermissionError("Shipment access is not authorized.")
    return actor


def central_actor_id(actor_id):
    return db.session.scalar(select(LifeIdentity.healthcare_identity_id).where(LifeIdentity.user_id == actor_id))


def _locked(shipment):
    return bool(shipment.arrival_locked_at or shipment.actual_warehouse_arrival_date or
                shipment.status in {SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE})


def _mapping_locked(shipment):
    # An already-issued arrival grant locks the destination. Master correction
    # remains possible until actual arrival commits, so a deactivation discovered
    # during the destination's final recheck can be corrected and retried.
    return bool(shipment.actual_warehouse_arrival_date or
                shipment.status in {SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE})


def _shipment(shipment_id, *, lock=False):
    stmt = select(Shipment).where(Shipment.id == _id(shipment_id, "Shipment ID"), Shipment.is_active.is_(True))
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    shipment = db.session.scalar(stmt)
    if shipment is None:
        raise ShipmentValidationError("Shipment was not found.")
    return shipment


def _version(shipment, expected):
    if _id(expected, "Routing Version", zero=True) != int(shipment.arrival_route_version or 0):
        raise ShipmentValidationError("Arrival Location changed in another session. Reload this Shipment and retry.")


def snapshot(shipment, *, actor_id=None, destination=None):
    """Bounded joins load only this shipment; no inventory or per-item remote reads."""
    lines = list(db.session.scalars(select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
        .options(joinedload(ShipmentLine.item).joinedload(Item.supplier),
                 joinedload(ShipmentLine.item).joinedload(Item.uom),
                 joinedload(ShipmentLine.purchase_order), joinedload(ShipmentLine.purchase_order_line),
                 selectinload(ShipmentLine.batches)).order_by(ShipmentLine.id).limit(10001).execution_options(populate_existing=True)))
    if not lines or len(lines) > 10000:
        raise ShipmentValidationError("Shipment must contain between 1 and 10,000 valid source lines.")
    item_ids = {line.item_id for line in lines}
    supplier_ids = {line.item.supplier_id for line in lines if line.item is not None}
    mappings = {(row.table_name, row.local_id): {"origin_instance": row.origin_instance,
                 "external_id": str(row.external_id), "table": row.table_name}
                for row in db.session.scalars(select(IntercompanyMapping).where(or_(
                    and_(IntercompanyMapping.table_name == "items", IntercompanyMapping.local_id.in_(item_ids)),
                    and_(IntercompanyMapping.table_name == "suppliers", IntercompanyMapping.local_id.in_(supplier_ids))))) }
    items, rows = {}, []
    for line in lines:
        item = line.item
        if item is None or line.purchase_order_line is None or line.purchase_order is None:
            raise ShipmentValidationError("Shipment contains unresolved Item or Purchase Order identities.")
        if item.id not in items:
            supplier = item.supplier
            unit = item.uom
            items[item.id] = {
                "id": str(item.id), "code": item.item_code, "name": item.item_name,
                "nupco_code": item.nupco_code, "item_type": item.item_type,
                "is_active": bool(item.is_active), "quantity": "0",
                "canonical_identity": mappings.get(("items", item.id)),
                "supplier": {"id": str(supplier.id), "name": supplier.name,
                    "identity_key": supplier.identity_key, "is_active": bool(supplier.is_active),
                    "canonical_identity": mappings.get(("suppliers", supplier.id))} if supplier else None,
                "uom": {"id": str(unit.id), "kind": unit.kind, "code": unit.code, "name": unit.name,
                    "symbol": unit.symbol, "source_standard": unit.source_standard,
                    "source_revision": unit.source_revision, "is_active": bool(unit.is_active)} if unit else None,
                "uom_legacy_value": item.uom_legacy_value, "uom_correction_required": bool(item.uom_correction_required),
            }
        items[item.id]["quantity"] = str(int(items[item.id]["quantity"]) + int(line.shipped_qty))
        rows.append({"id": str(line.id), "purchase_order_id": str(line.purchase_order_id),
            "purchase_order_ref": line.purchase_order.po_ref,
            "purchase_order_line_id": str(line.purchase_order_line_id),
            "po_line": str(line.purchase_order_line.line_number), "item_id": str(line.item_id),
            "quantity": str(line.shipped_qty),
            "batches": [{"id": str(batch.id), "batch_number": batch.batch_number,
                "mfg_date": batch.mfg_date.isoformat(), "exp_date": batch.exp_date.isoformat(),
                "quantity": str(batch.qty)} for batch in line.batches]})
    central = central_actor_id(actor_id) if actor_id is not None else None
    return {"actor_id": str(central) if central is not None else None,
        "shipment": {"id": str(shipment.id), "reference": shipment.shipment_ref,
            "dispatch_id": str(shipment.dispatch_id),
            "dispatch_reference": shipment.dispatch.dispatch_ref if shipment.dispatch else shipment.shipment_ref,
            "cleared_from_port_date": shipment.cleared_from_port_date.isoformat() if shipment.cleared_from_port_date else None,
            "sfda_status": shipment.sfda_status,
            "expected_arrival_date": shipment.expected_arrival_date.isoformat() if shipment.expected_arrival_date else None,
            "bl_number": shipment.bl_number, "container_number": shipment.container_number},
        "route_id": str(shipment.arrival_route_id) if shipment.arrival_route_id else None,
        "route_version": str(shipment.arrival_route_version or 0),
        "destination": destination or shipment.arrival_workspace or "healthcare", "items": list(items.values()), "lines": rows}


def _enqueue(shipment, operation, payload, *, operation_id=None):
    from apex_runtime.shipment_exchange import enqueue
    return enqueue(db.session(), operation, payload, aggregate=f"shipment:{shipment.id}", operation_id=operation_id)


def prepare_destination(shipment, *, arrival_workspace, actor_id, reason=None):
    """Called under the Shipment lock, inside clearance or a dedicated correction."""
    destination = _destination(arrival_workspace)
    if _locked(shipment):
        raise ShipmentValidationError(LOCKED_MESSAGE)
    previous = db.session.get(ShipmentArrivalRoute, shipment.arrival_route_id) if shipment.arrival_route_id else None
    if previous:
        previous.state = "WITHDRAWN"
        previous.updated_at = utcnow()
    route = ShipmentArrivalRoute(shipment_id=shipment.id, version=int(shipment.arrival_route_version or 0) + 1,
        destination=destination, state="ACTIVE" if destination == "life" else "PENDING",
        selected_by=actor_id, reason=reason)
    db.session.add(route); db.session.flush()
    old = shipment.arrival_workspace
    shipment.arrival_workspace = destination
    shipment.arrival_route_version = route.version
    shipment.arrival_route_id = route.id
    shipment.arrival_warehouse_id = None
    shipment.arrival_routing_status = "ACTIVE" if destination == "life" else "PENDING"
    shipment.arrival_verification_status = "NOT_REQUIRED" if destination == "life" else "VERIFICATION_PENDING"
    shipment.arrival_verification_summary = None
    payload = snapshot(shipment, actor_id=actor_id, destination=destination)
    route.source_snapshot = payload
    event_id = None
    # Life-only clearance never contacts Healthcare. A withdrawal is needed only
    # when Healthcare previously owned the pending receiving authorization.
    if destination == "healthcare" or (previous and previous.destination == "healthcare"):
        try:
            with db.session.begin_nested():
                event_id = _enqueue(shipment, "shipment.route", payload)
        except (RuntimeError, ValueError) as exc:
            # Real port clearance must survive a temporarily unavailable peer or
            # pairing configuration. This permanent route snapshot is retryable.
            shipment.arrival_routing_status = "PENDING"
            shipment.arrival_verification_summary = {"error": str(exc)[:500], "items": []}
    _add_activity(shipment=shipment, actor_id=actor_id, activity_type="ARRIVAL_LOCATION_SELECTED" if previous is None else "ARRIVAL_LOCATION_CHANGED",
        reason=reason, old_status=shipment.status, new_status=shipment.status,
        metadata={"previous_destination": old, "destination": destination, "route_id": route.id,
                  "route_version": route.version, "previous_route_id": previous.id if previous else None})
    add_audit_event(module="shipments", action="arrival_location_selected" if previous is None else "arrival_location_changed",
        summary=f"Arrival Location set to {shipment.arrival_workspace_label}.", entity_type="shipment", entity_id=shipment.id,
        reference=shipment.shipment_ref, actor_id=actor_id,
        metadata={"previous_destination": old, "destination": destination, "route_id": route.id,
                  "route_version": route.version, "reason": reason, "event_id": event_id})
    shipment._arrival_event_id = event_id
    return event_id


def deliver_after_commit(event_id):
    if not event_id:
        return {"status": "pending", "pending": True, "result": None}
    from apex_runtime.shipment_exchange import deliver_event
    try:
        return deliver_event(event_id)
    except (RuntimeError, ValueError, TimeoutError, ConnectionError):
        return {"status": "pending", "pending": True, "result": None, "event_id": event_id}


def change_destination(*, shipment_id, actor_id, arrival_workspace, expected_route_version, reason):
    _actor(actor_id, edit=True)
    reason = str(reason or "").strip()
    if not reason or len(reason) > 2000:
        raise ShipmentValidationError("Enter a change reason of at most 2,000 characters.")
    try:
        shipment = _shipment(shipment_id, lock=True)
        if _locked(shipment):
            raise ShipmentValidationError(LOCKED_MESSAGE)
        if shipment.status != SHIPMENT_CLEARED_PORT:
            raise ShipmentValidationError("Arrival Location can be changed after port clearance and before warehouse arrival.")
        _version(shipment, expected_route_version)
        if _destination(arrival_workspace) == shipment.arrival_workspace:
            raise ShipmentValidationError("Select a different Arrival Location.")
        event_id = prepare_destination(shipment, arrival_workspace=arrival_workspace, actor_id=actor_id, reason=reason)
        db.session.commit()
    except Exception:
        db.session.rollback(); raise
    delivery = deliver_after_commit(event_id) if event_id else {"pending": shipment.arrival_routing_status != "ACTIVE", "result": None}
    db.session.expire_all()
    return _shipment(shipment_id), delivery


def run_remote_action(*, shipment_id, actor_id, operation, values):
    _actor(actor_id)
    if operation not in {"shipment.verify", "shipment.map", "shipment.create", "shipment.route"}:
        raise ShipmentValidationError("Unknown shipment action.")
    try:
        shipment = _shipment(shipment_id, lock=True)
        _version(shipment, values.get("expected_route_version"))
        if _mapping_locked(shipment):
            raise ShipmentValidationError("Item mapping is locked after warehouse arrival. Use the authorized correction process.")
        if shipment.status not in {SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT}:
            raise ShipmentValidationError("Item verification is available at port arrival and before warehouse arrival.")
        preview = bool(shipment.status == SHIPMENT_CLEARED_PORT and shipment.arrival_workspace != "healthcare" and operation != "shipment.route")
        if preview and (str(values.get("arrival_workspace") or "").lower() != "healthcare" or _locked(shipment)):
            raise ShipmentValidationError("Select Sierra Healthcare Warehouse as the proposed Arrival Location before verifying its Item Master.")
        payload = snapshot(shipment, actor_id=actor_id, destination="healthcare" if operation != "shipment.route" else shipment.arrival_workspace)
        # Previewing a proposed destination may create an explicitly authorized
        # permanent mapping, but cannot change today's receiving authorization.
        if preview:
            payload["destination_preview"] = True
        if operation in {"shipment.map", "shipment.create"}:
            source_item = str(_id(values.get("source_item_id"), "Source Item ID"))
            if source_item not in {item["id"] for item in payload["items"]}:
                raise ShipmentValidationError("Selected Item does not belong to this Shipment.")
            payload.update({key: values.get(key) for key in ("destination_item_id", "item_values", "reason", "confirm_identity", "confirm_uom", "confirm_supplier", "expected_mapping_version")})
            payload["source_item_id"] = source_item
        event_id = _enqueue(shipment, operation, payload, operation_id=values.get("operation_id") or str(uuid4()))
        if not preview and operation in {"shipment.verify", "shipment.route"} and payload["destination"] == "healthcare":
            shipment.arrival_verification_status = "VERIFICATION_PENDING"
        if operation == "shipment.route":
            shipment.arrival_routing_status = "PENDING"
        db.session.commit()
    except Exception:
        db.session.rollback(); raise
    delivery = deliver_after_commit(event_id)
    db.session.expire_all()
    return _shipment(shipment_id), delivery


def remote_lookup(*, shipment_id, actor_id, operation, values):
    _actor(actor_id)
    shipment = _shipment(shipment_id)
    if _mapping_locked(shipment):
        raise ShipmentValidationError("Item mapping is locked after warehouse arrival.")
    if operation not in {"shipment.search/items", "shipment.search/suppliers", "shipment.options"}:
        raise ShipmentValidationError("Unknown Item lookup.")
    principal = central_actor_id(actor_id)
    if principal is None:
        raise PermissionError("A verified shared login is required for Healthcare Item Master access.")
    from apex_runtime.shipment_exchange import read
    return read(operation, {"actor_id": str(principal), "q": str(values.get("q") or "")[:160], "kind": values.get("kind"),
        "shipment_id": str(shipment.id)})


def arrival_payload(shipment, *, actor_id=None, can_edit=False):
    from flask import url_for
    summary = shipment.arrival_verification_summary or {}
    items = summary.get("items") or []
    total = int(summary.get("total_items", len(items)) or 0)
    matched = int(summary.get("matched_items", sum(row.get("status") == "MATCHED" for row in items)) or 0)
    principal = central_actor_id(actor_id) if actor_id is not None else None
    own_permissions = principal is not None and str(principal) == str(summary.get("_actor_id"))
    readiness = "ready" if shipment.arrival_routing_status in {"ACTIVE", "ARRIVAL_LOCKED", "COMPLETE"} and shipment.arrival_verification_status in {"ALL_ITEMS_VERIFIED", "NOT_REQUIRED"} else "pending"
    return {"destination": shipment.arrival_workspace, "destination_label": shipment.arrival_workspace_label,
        "routing_id": str(shipment.arrival_route_id) if shipment.arrival_route_id else None,
        "routing_version": str(shipment.arrival_route_version or 0), "locked": _locked(shipment),
        "can_change": bool(can_edit and shipment.status == SHIPMENT_CLEARED_PORT and not _locked(shipment)),
        "can_retry": bool(not _mapping_locked(shipment) and (
            shipment.arrival_routing_status in {"PENDING", "FAILED", "SYNC_PENDING"} or
            shipment.arrival_verification_status in {"VERIFICATION_PENDING", "VERIFICATION_UNAVAILABLE", "PENDING_ITEM_MAPPING"})),
        "arrival_status_label": "Arrival confirmed" if _mapping_locked(shipment) else
            "Arrival Authorization Pending" if shipment.arrival_locked_at else "Awaiting Warehouse Arrival",
        "readiness": readiness, "status_label": shipment.item_verification_label,
        "sync_status": shipment.routing_status_label, "counts": {"total": total, "matched": matched, "unresolved": max(total - matched, 0)},
        "items": items, "can_map": bool(own_permissions and summary.get("can_map")),
        "can_create": bool(own_permissions and summary.get("can_create")),
        "urls": {name: url_for("shipments.arrival_" + name, shipment_id=shipment.id)
                 for name in ("verify", "change", "search", "options", "map", "create", "retry")},
        "progress": summary.get("receiving_progress"), "error": summary.get("error")}


def apply_ack(session, envelope, result):
    """Acknowledge only the current source routing version; stale replies are history."""
    payload = envelope["payload"]
    shipment = session.scalar(select(Shipment).where(Shipment.id == int(payload["shipment"]["id"]))
        .with_for_update().execution_options(populate_existing=True))
    if shipment is None or int(shipment.arrival_route_version or 0) != int(payload.get("route_version") or 0):
        return
    if payload.get("destination_preview"):
        # The signed response remains in the existing inbox/outbox audit trail.
        # Its result is returned to the popup without replacing Life readiness.
        return
    operation = envelope["operation"]
    route = session.get(ShipmentArrivalRoute, shipment.arrival_route_id) if shipment.arrival_route_id else None
    if _mapping_locked(shipment):
        # A delayed verification response cannot rewrite mappings used by actual
        # receiving. The original inbox/outbox records retain that response.
        return
    if result.get("ok", True) is False:
        summary = dict(shipment.arrival_verification_summary or {})
        summary["error"] = str(result.get("error") or "Healthcare verification is unavailable.")[:1000]
        shipment.arrival_verification_summary = summary
        if operation in {"shipment.verify", "shipment.route"}:
            shipment.arrival_verification_status = "VERIFICATION_UNAVAILABLE"
        if operation == "shipment.route":
            shipment.arrival_routing_status = "FAILED"
        return
    if payload.get("destination") == "life":
        shipment.arrival_verification_status = "NOT_REQUIRED"
        shipment.arrival_routing_status = "ACTIVE"
        if route: route.state = "ACTIVE"
        return
    verification = result.get("verification", result)
    if "items" in verification:
        summary = dict(verification)
        summary["_actor_id"] = payload.get("actor_id")
        shipment.arrival_verification_summary = summary
        shipment.arrival_verification_status = "ALL_ITEMS_VERIFIED" if verification.get("ready") else "PENDING_ITEM_MAPPING"
        if route and verification.get("ready"):
            if route.source_snapshot and _stock_signature(route.source_snapshot) != _stock_signature(payload):
                raise ShipmentValidationError("Shipment quantities or batch identities changed during Item verification.")
            route.source_snapshot = payload
    if operation == "shipment.route":
        shipment.arrival_routing_status = "ACTIVE"
        if route:
            route.state = "ACTIVE"
            handover_id = result.get("handover_id") or result.get("routing_id")
            route.remote_handover_id = _id(handover_id, "Healthcare Handover ID") if handover_id else None
    local_actor = session.scalar(select(LifeIdentity.user_id).where(LifeIdentity.healthcare_identity_id == int(payload["actor_id"]))) if payload.get("actor_id") else None
    add_audit_event(module="shipments", action="shipment_item_verification", summary="Healthcare Item Master verification was synchronized.",
        entity_type="shipment", entity_id=shipment.id, reference=shipment.shipment_ref, actor_id=local_actor,
        metadata={"event_id": envelope["event_id"], "route_id": shipment.arrival_route_id,
                  "route_version": shipment.arrival_route_version, "status": shipment.arrival_verification_status,
                  "items": [{key: row.get(key) for key in ("source_item_id", "destination_item_id", "mapping_id", "status")} for row in verification.get("items", [])]})


def require_life_destination(shipment, *, expected_route_version=None, arrival=False):
    if shipment.arrival_workspace != "life":
        raise ShipmentValidationError("This Shipment is not authorized for Sierra Life receiving. Check Arrival Location in Shipments.")
    if expected_route_version is not None:
        _version(shipment, expected_route_version)
    if not shipment.arrival_route_id:
        raise ShipmentValidationError("Select and save the Shipment Arrival Location before receiving.")
    route = db.session.get(ShipmentArrivalRoute, shipment.arrival_route_id)
    if not route or route.shipment_id != shipment.id or route.destination != "life" or route.version != shipment.arrival_route_version or route.state == "WITHDRAWN":
        raise ShipmentValidationError("This receiving authorization has been withdrawn. Reload the queue.")
    if arrival:
        if _locked(shipment):
            raise ShipmentValidationError("Warehouse arrival has already been confirmed for this Shipment.")
        shipment.arrival_locked_at = utcnow()
        shipment.arrival_routing_status = "ARRIVAL_LOCKED"
        route.state = "ARRIVED"
        route.authorized_at = route.arrived_at = utcnow()
        route.authorization_key = route.authorization_key or str(uuid4())
    return route


def _authority(session, payload, *, allow_arrived=False):
    shipment = _shipment(payload.get("shipment_id"), lock=True)
    _version(shipment, payload.get("route_version"))
    if shipment.arrival_workspace != "healthcare" or str(shipment.arrival_route_id) != str(payload.get("route_id")):
        raise ShipmentValidationError("This Healthcare receiving authorization has been withdrawn. Reload the receiving queue.")
    route = session.scalar(select(ShipmentArrivalRoute).where(ShipmentArrivalRoute.id == shipment.arrival_route_id).with_for_update())
    if route is None or route.shipment_id != shipment.id or route.version != shipment.arrival_route_version or route.destination != "healthcare" or route.state == "WITHDRAWN":
        raise ShipmentValidationError("This Healthcare receiving authorization is no longer active.")
    if not route.remote_handover_id:
        raise ShipmentValidationError("Healthcare receiving handover synchronization must complete before warehouse arrival.")
    if str(route.remote_handover_id) != str(payload.get("handover_id")):
        raise ShipmentValidationError("Healthcare Handover identity does not match the current receiving authorization.")
    if shipment.status != SHIPMENT_CLEARED_PORT and not (allow_arrived and shipment.status in {SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}):
        raise ShipmentValidationError("Shipment is not eligible for this warehouse action.")
    return shipment, route


def _remote_actor(session, payload):
    central = _id(payload.get("actor_id"), "Responsible User ID")
    return session.scalar(select(LifeIdentity.user_id).where(LifeIdentity.healthcare_identity_id == central)), central


def _stock_signature(payload):
    return sorted((str(row["id"]), str(row["purchase_order_id"]), str(row["purchase_order_line_id"]),
        str(row["item_id"]), str(row["quantity"]),
        tuple(sorted((str(batch["id"]), str(batch["quantity"]), batch["batch_number"], batch["mfg_date"], batch["exp_date"])
                     for batch in row.get("batches", [])))) for row in payload.get("lines", []))


def _item_signature(item):
    supplier = item.get("supplier") or {}
    unit = item.get("uom") or {}
    return (str(item.get("id")), item.get("code"), item.get("nupco_code"), item.get("item_type"),
        str(supplier.get("id")), supplier.get("identity_key"),
        str(unit.get("id")), unit.get("kind"), unit.get("code"), unit.get("name"), unit.get("symbol"), unit.get("source_standard"))


def _revalidate_source(shipment, route):
    saved = route.source_snapshot or {}
    item_ids = [_id(item["id"], "Source Item ID") for item in saved.get("items", [])]
    # The source authorization transaction also fences concurrent master edits.
    items = list(db.session.scalars(select(Item).where(Item.id.in_(item_ids)).order_by(Item.id)
        .with_for_update().execution_options(populate_existing=True)))
    supplier_ids = sorted({item.supplier_id for item in items if item.supplier_id is not None})
    unit_ids = sorted({item.uom_id for item in items if item.uom_id is not None})
    if supplier_ids:
        list(db.session.scalars(select(Supplier).where(Supplier.id.in_(supplier_ids)).order_by(Supplier.id)
            .with_for_update().execution_options(populate_existing=True)))
    if unit_ids:
        list(db.session.scalars(select(MeasurementUnit).where(MeasurementUnit.id.in_(unit_ids)).order_by(MeasurementUnit.id)
            .with_for_update().execution_options(populate_existing=True)))
    current = snapshot(shipment)
    if _stock_signature(saved) != _stock_signature(current):
        raise ShipmentValidationError("Shipment source quantities or exact batch identities changed. Review routing before arrival.")
    verified = {str(item["id"]): _item_signature(item) for item in saved.get("items", [])}
    for item in current["items"]:
        supplier = item.get("supplier") or {}; unit = item.get("uom") or {}
        if not item.get("is_active"):
            raise ShipmentValidationError(f"Source Item {item['code']} is inactive. Correct and verify Item Master before warehouse arrival.")
        if not supplier.get("is_active") or not unit.get("is_active") or item.get("uom_correction_required"):
            raise ShipmentValidationError(f"Source Item {item['code']} requires Supplier or Unit of Measurement correction before warehouse arrival.")
        if verified.get(item["id"]) != _item_signature(item):
            raise ShipmentValidationError(f"Source Item {item['code']} changed after verification. Verify the shipment again before warehouse arrival.")


def handle_command(operation, payload, source_instance, event_id, session):
    """Called only by the paired signed inbox; never commits a second transaction."""
    if operation not in {"shipment.authorize_arrival", "shipment.arrival_confirmed", "shipment.receiving_progress"}:
        raise ShipmentValidationError("Unsupported shipment coordination operation.")
    shipment, route = _authority(session, payload, allow_arrived=True)
    local_actor, central_actor = _remote_actor(session, payload)
    key = str(payload.get("authorization_key") or "").strip()
    if not key or len(key) > 64:
        raise ShipmentValidationError("A stable warehouse arrival authorization identity is required.")
    warehouse_id = _id(payload.get("warehouse_id"), "Healthcare Warehouse ID")
    if operation == "shipment.authorize_arrival":
        from SIERRA_LIFE.app.modules.warehouse_receipts.services import _parse_business_date
        arrival = _parse_business_date(payload.get("arrival_date"), "Warehouse Arrival Date")
        if not shipment.cleared_from_port_date or arrival < shipment.cleared_from_port_date:
            raise ShipmentValidationError("Warehouse Arrival Date cannot precede Cleared from Port Date.")
        if route.authorization_key:
            if route.authorization_key != key or shipment.arrival_warehouse_id != warehouse_id or route.authorization_date != arrival:
                raise ShipmentValidationError("Warehouse arrival was already authorized by another operation.")
        else:
            if _locked(shipment):
                raise ShipmentValidationError(LOCKED_MESSAGE)
            if route.state != "ACTIVE" or shipment.arrival_routing_status != "ACTIVE":
                raise ShipmentValidationError("Routing synchronization must finish before warehouse arrival.")
            if shipment.arrival_verification_status != "ALL_ITEMS_VERIFIED":
                raise ShipmentValidationError("Warehouse arrival cannot be confirmed because one or more shipment items are not correctly mapped to Sierra Healthcare Item Master. Resolve the listed items before continuing.")
            _revalidate_source(shipment, route)
            route.authorization_key = key
            route.authorization_date = arrival
            route.authorized_at = utcnow()
            route.state = "ARRIVAL_AUTHORIZED"
            route.remote_handover_id = _id(payload.get("handover_id"), "Healthcare Handover ID")
            shipment.arrival_locked_at = route.authorized_at
            shipment.arrival_warehouse_id = warehouse_id
            shipment.arrival_routing_status = "SYNC_PENDING"
            _add_activity(shipment=shipment, actor_id=local_actor, activity_type="ARRIVAL_AUTHORIZED", reason=None,
                old_status=shipment.status, new_status=shipment.status,
                metadata={"route_id": route.id, "route_version": route.version, "authorization_key": key,
                    "warehouse_id": warehouse_id, "destination": "healthcare", "central_actor_id": central_actor})
        return {"ok": True, "shipment_id": str(shipment.id), "route_id": str(route.id),
            "route_version": str(route.version), "destination": "healthcare", "warehouse_id": str(warehouse_id),
            "authorization_key": key, "arrival_date": arrival.isoformat(), "handover_id": str(route.remote_handover_id)}
    if route.authorization_key != key or shipment.arrival_warehouse_id != warehouse_id:
        raise ShipmentValidationError("The warehouse arrival authorization does not match this Shipment.")
    if operation == "shipment.arrival_confirmed":
        from SIERRA_LIFE.app.modules.warehouse_receipts.services import _parse_business_date
        arrival = _parse_business_date(payload.get("arrival_date"), "Warehouse Arrival Date")
        if route.authorization_date != arrival:
            raise ShipmentValidationError("Warehouse Arrival Date differs from its authoritative authorization.")
        if arrival < shipment.cleared_from_port_date:
            raise ShipmentValidationError("Warehouse Arrival Date cannot precede Cleared from Port Date.")
        if shipment.actual_warehouse_arrival_date and shipment.actual_warehouse_arrival_date != arrival:
            raise ShipmentValidationError("Previously confirmed Warehouse Arrival Date cannot be replaced by synchronization.")
        if shipment.status == SHIPMENT_CLEARED_PORT:
            old = shipment.status
            shipment.status = SHIPMENT_ARRIVED_WAREHOUSE
            shipment.actual_warehouse_arrival_date = arrival
            route.state = "ARRIVED"; route.arrived_at = utcnow()
            shipment.arrival_routing_status = "ARRIVAL_LOCKED"
            _add_activity(shipment=shipment, actor_id=local_actor, activity_type="STATUS_CHANGED", reason=None,
                old_status=old, new_status=shipment.status,
                metadata={"destination": "healthcare", "route_id": route.id, "warehouse_id": warehouse_id,
                    "actual_warehouse_arrival_date": arrival.isoformat(), "central_actor_id": central_actor, "event_id": event_id})
    else:
        if shipment.status not in {SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}:
            raise ShipmentValidationError("Warehouse arrival synchronization must complete before receiving progress.")
        records = payload.get("receipts")
        if not isinstance(records, list) or not records or len(records) > 10000:
            raise ShipmentValidationError("Receiving synchronization must contain valid bounded receipt records.")
        lines = {line.id: line for line in session.scalars(select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id))}
        batches = {batch.id: batch for batch in session.scalars(select(ShipmentLineBatch).where(ShipmentLineBatch.shipment_line_id.in_(lines)))}
        existing = {row.destination_receipt_id: row for row in session.scalars(select(ShipmentReceiptAcknowledgement)
            .where(ShipmentReceiptAcknowledgement.shipment_id == shipment.id).with_for_update())}
        verified = {str(item.get("source_item_id")): str(item.get("destination_item_id")) for item in (shipment.arrival_verification_summary or {}).get("items", []) if item.get("status") == "MATCHED"}
        for record in records:
            line_id = _id(record.get("source_shipment_line_id"), "Shipment Line ID")
            line = lines.get(line_id)
            if line is None:
                raise ShipmentValidationError("Receiving progress refers to a different Shipment Line.")
            batch_id = _id(record.get("source_shipment_batch_id"), "Shipment Batch ID") if record.get("source_shipment_batch_id") else None
            if batch_id and (batch_id not in batches or batches[batch_id].shipment_line_id != line_id):
                raise ShipmentValidationError("Receiving progress has an invalid original Shipment Batch identity.")
            remote_item = _id(record.get("item_id"), "Healthcare Item ID")
            if verified.get(str(line.item_id)) != str(remote_item):
                raise ShipmentValidationError("Received Item does not match the verified permanent intercompany mapping.")
            remote_receipt = _id(record.get("id"), "Healthcare Receipt ID")
            if _id(record.get("warehouse_id"), "Receipt Warehouse ID") != warehouse_id:
                raise ShipmentValidationError("The Healthcare Receipt belongs to a different receiving Warehouse.")
            quantities = {field: _id(record.get(field, 0), field.replace("_", " "), zero=True) for field in ("good_qty", "damage_qty", "missing_qty")}
            accounted = sum(quantities.values())
            if not accounted or accounted > 9223372036854775807:
                raise ShipmentValidationError("Received quantity is invalid.")
            occurred = datetime.fromisoformat(str(record.get("occurred_at") or "").replace("Z", "+00:00"))
            if occurred.tzinfo is None:
                raise ShipmentValidationError("Receiving timestamp requires its actual time zone.")
            values = {"route_id": route.id, "shipment_id": shipment.id, "shipment_line_id": line.id,
                "shipment_line_batch_id": batch_id, "purchase_order_id": line.purchase_order_id,
                "purchase_order_line_id": line.purchase_order_line_id, "item_id": line.item_id,
                "destination_instance": source_instance, "destination_receipt_id": remote_receipt,
                "destination_receipt_ref": str(record.get("reference") or "")[:64] or None,
                "destination_item_id": remote_item, "destination_warehouse_id": warehouse_id,
                "destination_batch_id": _id(record["destination_batch_id"], "Healthcare Batch ID") if record.get("destination_batch_id") else None,
                "destination_inventory_receipt_id": _id(record.get("destination_inventory_receipt_id") or record.get("inventory_receipt_id"), "Healthcare Inventory Receipt ID") if record.get("destination_inventory_receipt_id") or record.get("inventory_receipt_id") else None,
                "batch_number": str(record.get("batch_number") or "")[:128] or None,
                "mfg_date": date.fromisoformat(record["mfg_date"]) if record.get("mfg_date") else None,
                "exp_date": date.fromisoformat(record["exp_date"]) if record.get("exp_date") else None,
                "accounted_qty": accounted, **quantities, "occurred_at": occurred}
            prior = existing.get(remote_receipt)
            if prior:
                if any(getattr(prior, key) != value for key, value in values.items()):
                    raise ShipmentValidationError("An existing Healthcare receipt acknowledgment cannot be overwritten with different quantities or identities.")
                continue
            row = ShipmentReceiptAcknowledgement(**values)
            session.add(row); existing[remote_receipt] = row
        totals = {}
        batch_totals = {}
        for row in existing.values():
            totals[row.shipment_line_id] = totals.get(row.shipment_line_id, 0) + row.accounted_qty
            if row.shipment_line_batch_id:
                batch_totals[row.shipment_line_batch_id] = batch_totals.get(row.shipment_line_batch_id, 0) + row.accounted_qty
        if any(quantity > lines[line_id].shipped_qty for line_id, quantity in totals.items()) or any(quantity > batches[batch_id].qty for batch_id, quantity in batch_totals.items()):
            raise ShipmentValidationError("Healthcare receipts exceed the exact originating Shipment quantity.")
        session.flush()
        progress = {"accounted_qty": str(sum(row.accounted_qty for row in existing.values())),
            "good_qty": str(sum(row.good_qty for row in existing.values())),
            "damage_qty": str(sum(row.damage_qty for row in existing.values())),
            "missing_qty": str(sum(row.missing_qty for row in existing.values())),
            "receipt_references": [row.destination_receipt_ref for row in existing.values() if row.destination_receipt_ref]}
        summary = dict(shipment.arrival_verification_summary or {}); summary["receiving_progress"] = progress
        shipment.arrival_verification_summary = summary
        if all(totals.get(line.id, 0) == line.shipped_qty for line in lines.values()):
            old = shipment.status; shipment.status = SHIPMENT_RECEIVED_WAREHOUSE
            shipment.arrival_routing_status = "COMPLETE"
            if old != shipment.status:
                _add_activity(shipment=shipment, actor_id=local_actor, activity_type="STATUS_CHANGED", reason=None,
                    old_status=old, new_status=shipment.status, metadata={"destination": "healthcare", "route_id": route.id, **progress})
    session.flush()
    from SIERRA_LIFE.app.modules.procurement.services import refresh_po_status
    po_ids = tuple(session.scalars(select(ShipmentLine.purchase_order_id).where(ShipmentLine.shipment_id == shipment.id).distinct()))
    for po in session.scalars(select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids)).order_by(PurchaseOrder.id).with_for_update()):
        refresh_po_status(po)
    add_audit_event(module="shipments", action=operation.replace("shipment.", ""),
        summary="Healthcare warehouse progress synchronized to the originating Shipment.", entity_type="shipment", entity_id=shipment.id,
        reference=shipment.shipment_ref, actor_id=local_actor,
        metadata={"event_id": event_id, "source_instance": source_instance, "central_actor_id": central_actor,
                  "route_id": route.id, "route_version": route.version, "warehouse_id": warehouse_id, "status": shipment.status})
    return {"ok": True, "shipment_id": str(shipment.id), "route_id": str(route.id), "route_version": str(route.version), "status": shipment.status}
