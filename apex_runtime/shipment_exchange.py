"""Shipment commands on the existing signed intercompany outbox/inbox.

Each workspace keeps its own session and transaction. A command, its domain
changes and the inbox result commit together. Replayed deliveries return the
stored result; a lost acknowledgement cannot repeat a master or stock write.
The original Life shipment remains the exclusive arrival authority.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import hmac
from importlib import import_module
import json
from uuid import UUID, uuid4, uuid5

from flask import current_app, has_request_context
from sqlalchemy import select, func, text
from sqlalchemy.dialects.postgresql import insert

PROTOCOL = "shipment-v1"
OPERATIONS = {
    "healthcare": frozenset({"shipment.verify", "shipment.map", "shipment.create", "shipment.route"}),
    "life": frozenset({"shipment.authorize_arrival", "shipment.arrival_confirmed", "shipment.receiving_progress"}),
}
READS = frozenset({"shipment.search/items", "shipment.search/suppliers", "shipment.options"})


def _modules():
    workspace = current_app.config.get("APPLICATION_WORKSPACE")
    if workspace not in OPERATIONS:
        workspace = "life" if current_app.import_name.startswith("SIERRA_LIFE.") else "healthcare" if current_app.import_name.startswith("SIERRA_HEALTHCARE.") else None
    if workspace not in OPERATIONS:
        raise RuntimeError("The shipment exchange requires an identified application workspace.")
    package = "SIERRA_LIFE.app" if workspace == "life" else "SIERRA_HEALTHCARE.app"
    return workspace, package, import_module(package + ".extensions").db, import_module(package + ".independent.models"), import_module(package + ".independent.integration")


def _handler(package, workspace):
    return import_module(package + (".modules.shipments.arrival_routing" if workspace == "life" else ".modules.warehouse_receipts.intercompany"))


def _paired(session):
    workspace, package, db, models, integration = _modules()
    destination = "healthcare" if workspace == "life" else "life"
    instance = import_module(package + ".independent.database").database_identity(session.connection(), workspace)
    peer = session.scalar(select(models.IntercompanyPeer.instance_id).where(models.IntercompanyPeer.workspace == destination).with_for_update(read=True))
    if not peer or peer == instance:
        raise RuntimeError("The destination database pairing is unavailable. Routing remains pending until the existing intercompany connection is restored.")
    return workspace, destination, instance, peer


def enqueue(session, operation, payload, *, aggregate, operation_id=None):
    """Add to the caller's local transaction; deliberately does not commit."""
    workspace, package, db, models, integration = _modules()
    here, destination, instance, peer = _paired(session)
    if operation not in OPERATIONS[destination] or not isinstance(payload, dict):
        raise ValueError("Unsupported shipment command for this destination.")
    aggregate = str(aggregate)
    if not aggregate or len(aggregate) > 96:
        raise ValueError("Invalid shipment command aggregate.")
    # Copy only serializable values. No ORM objects, sessions or credentials can
    # cross the already authenticated transport boundary.
    clean = json.loads(integration.canonical(payload))
    if operation_id is None:
        event_id = str(uuid4())
    else:
        key = str(operation_id)
        if not key or len(key) > 160:
            raise ValueError("Invalid shipment operation identity.")
        event_id = str(uuid5(UUID(instance), "shipment:" + key))
    session.execute(text("select pg_advisory_xact_lock(hashtext(:key))"), {"key": "shipment-operation:" + event_id})
    existing = session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == event_id))
    if existing is not None:
        old = existing.payload
        if old.get("protocol") != PROTOCOL or old.get("operation") != operation or old.get("aggregate") != aggregate or old.get("payload") != clean:
            raise ValueError("This shipment operation identity was already used with different information.")
        return event_id
    stream = instance + ":ship:" + aggregate
    revision = session.execute(insert(models.IntercompanyStream.__table__).values(key=stream, revision=1)
        .on_conflict_do_update(index_elements=["key"], set_={"revision": models.IntercompanyStream.revision + 1})
        .returning(models.IntercompanyStream.revision)).scalar_one()
    envelope = {"schema": 2, "protocol": PROTOCOL, "source": here, "source_instance": instance,
        "destination": destination, "destination_instance": peer, "event_id": event_id,
        "stream": stream, "revision": int(revision), "aggregate": aggregate,
        "operation": operation, "payload": clean}
    session.add(models.IntercompanyOutbox(event_id=event_id, stream=stream, revision=revision,
        destination=destination, payload=envelope, signature=integration.sign(envelope)))
    return event_id


def _validate(envelope, signature, session):
    workspace, package, db, models, integration = _modules()
    if not isinstance(envelope, dict) or not isinstance(signature, str) or not hmac.compare_digest(integration.sign(envelope), signature):
        raise ValueError("Shipment integration signature is invalid.")
    if envelope.get("schema") != 2 or envelope.get("protocol") != PROTOCOL or envelope.get("destination") != workspace:
        raise ValueError("Wrong shipment integration destination or schema.")
    here, peer_workspace, instance, peer = _paired(session)
    if envelope.get("source") != peer_workspace or envelope.get("source_instance") != peer or envelope.get("destination_instance") != instance:
        raise ValueError("Shipment delivery does not match the reviewed database pairing.")
    if envelope.get("operation") not in OPERATIONS[workspace] or not isinstance(envelope.get("payload"), dict):
        raise ValueError("Unsupported shipment integration command.")
    aggregate = envelope.get("aggregate")
    if not isinstance(aggregate, str) or not aggregate or len(aggregate) > 96 or envelope.get("stream") != peer + ":ship:" + aggregate:
        raise ValueError("Invalid shipment integration stream.")
    if type(envelope.get("revision")) is not int or envelope["revision"] <= 0:
        raise ValueError("Invalid shipment integration revision.")
    try:
        if str(UUID(envelope["event_id"])) != envelope["event_id"]:
            raise ValueError()
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("Invalid shipment event identity.") from None


def apply(envelope, signature):
    """Called by the existing /events endpoint in its destination context."""
    workspace, package, db, models, integration = _modules()
    session = db.session()
    _validate(envelope, signature, session)
    session.info["integration_suppress"] = True
    session.execute(text("select pg_advisory_xact_lock(hashtext(:key))"), {"key": envelope["stream"]})
    digest = sha256(integration.canonical(envelope)).hexdigest()
    previous = session.scalar(select(models.IntercompanyInbox).where(models.IntercompanyInbox.event_id == envelope["event_id"]))
    if previous is not None:
        if previous.payload_sha256 != digest:
            raise ValueError("Duplicate shipment event payload differs from its original.")
        result = previous.result_payload
        session.rollback()
        return {"status": "duplicate", "event_id": envelope["event_id"], "result": result}
    latest = session.scalar(select(func.max(models.IntercompanyInbox.revision)).where(
        models.IntercompanyInbox.source_instance == envelope["source_instance"],
        models.IntercompanyInbox.stream == envelope["stream"])) or 0
    if envelope["revision"] != latest + 1:
        raise ValueError("An earlier shipment event must be delivered first.")
    try:
        # A rejected business command is acknowledged with no partial writes.
        # Communication/database failures escape and remain durably retryable.
        with session.begin_nested():
            result = _handler(package, workspace).handle_command(envelope["operation"], envelope["payload"],
                source_instance=envelope["source_instance"], event_id=envelope["event_id"], session=session)
            if not isinstance(result, dict):
                raise RuntimeError("Shipment command did not return a structured result.")
            result = {"ok": True, **result}
            if not result.get("ok"):
                # Domain handlers may return rejection details without writes.
                # Raise inside the savepoint to guarantee no rejected mutation.
                raise _Rejected(result)
    except _Rejected as error:
        result = error.result
    except (ValueError, PermissionError) as error:
        result = {"ok": False, "error": str(error)[:2000], "status": 403 if isinstance(error, PermissionError) else 409}
    result = json.loads(integration.canonical(result))
    session.add(models.IntercompanyInbox(source_instance=envelope["source_instance"], event_id=envelope["event_id"],
        stream=envelope["stream"], revision=envelope["revision"], payload_sha256=digest, result_payload=result))
    session.commit()
    return {"status": "delivered", "event_id": envelope["event_id"], "result": result}


class _Rejected(Exception):
    def __init__(self, result):
        self.result = result


def _deliver_one(event_id, *, fail_after_apply=False):
    workspace, package, db, models, integration = _modules()
    session = db.session()
    row = session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == event_id)
        .with_for_update(skip_locked=True))
    if row is None:
        session.rollback()
        return {"status": "pending", "event_id": event_id, "result": None, "pending": True}
    if row.payload.get("protocol") != PROTOCOL:
        raise ValueError("This is not a shipment operation.")
    if row.acknowledged_at:
        result = row.result_payload
        session.rollback()
        return {"status": "duplicate", "event_id": event_id, "result": result, "pending": False}
    # Do not hold a database lock or a web pool slot during signed I/O.
    # A simultaneous interactive retry can only replay the same inbox result.
    envelope, signature = row.payload, row.signature
    session.rollback()
    try:
        remote = import_module(package + ".federation.transport").remote_call
        response = remote("events", {"envelope": envelope, "signature": signature})
        if response.get("event_id") != event_id or response.get("status") not in {"delivered", "duplicate"} or not isinstance(response.get("result"), dict):
            raise RuntimeError("The destination did not acknowledge the shipment operation.")
        if fail_after_apply:
            raise RuntimeError("Simulated lost shipment acknowledgement after destination commit.")
        result = response["result"]
        row = session.scalar(select(models.IntercompanyOutbox).where(
            models.IntercompanyOutbox.event_id == event_id).with_for_update()
            .execution_options(populate_existing=True))
        if row is None or row.signature != signature or row.payload != envelope:
            raise RuntimeError("Shipment event changed before acknowledgement.")
        if row.acknowledged_at:
            result = row.result_payload
            session.rollback()
            return {"status": "duplicate", "event_id": event_id, "result": result, "pending": False}
        row.attempts += 1
        row.retry_after = None
        with session.begin_nested():
            _handler(package, workspace).apply_ack(session, row.payload, result)
        row.result_payload = result
        row.acknowledged_at = import_module(package + ".core.timezone").utcnow()
        row.last_error = None
        session.commit()
        return {"status": response["status"], "event_id": event_id, "result": result, "pending": False}
    except Exception as error:
        # Preserve the pending command after destination or local-ack failure.
        # Destination inbox replay safely returns the original committed result.
        session.rollback()
        row = session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == event_id).with_for_update())
        if row and not row.acknowledged_at:
            from .order_delivery import retry_time
            row.attempts += 1
            row.retry_after = retry_time(row.attempts, import_module(package + ".core.timezone").utcnow())
            row.last_error = (str(error)[:400] if isinstance(error, (ValueError, RuntimeError)) else
                              type(error).__name__ + ": shipment synchronization remains pending; retry the existing operation.")
            session.commit()
        current_app.logger.warning("Shipment synchronization pending: event=%s error_type=%s", event_id, type(error).__name__)
        return {"status": "pending", "event_id": event_id, "result": None, "pending": True,
                "error": "Shipment synchronization is pending. Retry after the destination is available."}


def deliver_event(event_id, *, fail_after_apply=False):
    """Deliver only this shipment's preceding commands, in isolated sessions.

    The caller must commit its business transaction first. No user request
    session or locked shipment crosses the integration boundary.
    """
    application = current_app._get_current_object()
    def run():
        with application.app_context():
            workspace, package, db, models, integration = _modules()
            target = db.session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == str(event_id)))
            if target is None:
                raise ValueError("Shipment operation was not found.")
            event_ids = list(db.session.scalars(select(models.IntercompanyOutbox.event_id).where(
                models.IntercompanyOutbox.stream == target.stream,
                models.IntercompanyOutbox.revision <= target.revision,
                models.IntercompanyOutbox.acknowledged_at.is_(None)).order_by(models.IntercompanyOutbox.revision).limit(25)))
            db.session.remove()
            for identifier in event_ids:
                result = _deliver_one(identifier, fail_after_apply=bool(fail_after_apply and identifier == str(event_id)))
                db.session.remove()
                if result["pending"] or identifier == str(event_id):
                    return result
            return _deliver_one(str(event_id), fail_after_apply=fail_after_apply)
    if has_request_context():
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(run).result()
    return run()


def read(operation, payload):
    """Bounded, read-only Item/Supplier search on the existing signed API."""
    workspace, package, db, models, integration = _modules()
    if workspace != "life" or operation not in READS or not isinstance(payload, dict):
        raise ValueError("Unsupported shipment master-data lookup.")
    here, destination, instance, peer = _paired(db.session())
    return import_module(package + ".federation.transport").remote_call("shipment/read", {
        "operation": operation, "payload": payload, "source_instance": instance, "destination_instance": peer})


def apply_read(payload):
    workspace, package, db, models, integration = _modules()
    here, peer_workspace, instance, peer = _paired(db.session())
    if workspace != "healthcare" or payload.get("source_instance") != peer or payload.get("destination_instance") != instance:
        raise ValueError("Shipment lookup does not match the reviewed database pairing.")
    if payload.get("operation") not in READS or not isinstance(payload.get("payload"), dict):
        raise ValueError("Unsupported shipment master-data lookup.")
    result = _handler(package, workspace).handle_read(payload["operation"], payload["payload"], source_instance=peer)
    if not isinstance(result, dict):
        raise RuntimeError("Shipment lookup did not return structured options.")
    return result
