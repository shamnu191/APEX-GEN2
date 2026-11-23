"""Explicit Healthcare operational ownership graph for the 0197 reset scope.

This module never authenticates, commits, opens another database, or runs from
startup. The common maintenance service owns those gates and the transaction.
SQL identifiers below come from this reviewed ownership manifest or SQLAlchemy
reflection, never from a request. Foreign keys do not confer deletion authority.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import json
from uuid import UUID

from sqlalchemy import MetaData, Table, and_, delete, exists, func, inspect, or_, select, text, true, update
from sqlalchemy.dialects.postgresql import insert

from SIERRA_HEALTHCARE.app.extensions import db
from .constants import COMPLETE_OPERATIONS, RESET_LOCK_KEY, SCOPE_VERSION


# Explicit 0200 ownership is reviewed per SQLAlchemy model. Never broaden
# scope based on table-name patterns or foreign-key cascade permissions.
from .ownership_0200 import (
    BUSINESS_GROUPS, BUSINESS_OWNERS, BUSINESS_TABLES, EXPECTED_MODELS,
    FULL_DELETE_TABLES, PRESERVED_GROUPS, PRESERVED_OWNERS, PRESERVED_TABLES,
    SELECTIVE_TABLES,
)
OWNERSHIP = {name: tuple(sorted(rows)) for name, rows in BUSINESS_GROUPS.items()}
TABLE_MODULE = BUSINESS_OWNERS
SCOPED_TABLES = FULL_DELETE_TABLES
# All shipment states are in the new complete business-data scope.
RECEIVED_SHIPMENT_TABLES = frozenset()
OWNED_SOURCES = frozenset((
    'TASK', 'DELIVERY_REQUEST', 'SHIPMENT', 'PURCHASE_ORDER', 'OPERATIONS',
    'INVENTORY', 'BOOKING', 'TRANSFER', 'Internal Transfer', 'WAREHOUSE_RECEIPT',
    'SALES_ORDER_REQUEST', 'FACTORY_QUANTITY_PROPOSAL',
))
OWNED_EMAIL_EVENTS = frozenset((
    'SALES_PO_CREATED', 'SALES_ORDER_SUBMITTED', 'SALES_ORDER_APPROVED',
    'WAREHOUSE_ALLOCATION_COMPLETED', 'BOOKING_CREATED',
    'DELIVERY_REQUEST_CREATED', 'SHIPMENT_RECEIVED', 'TASK_ASSIGNMENT',
))

# Insertion identities retained after deleting their transaction records. No
# workbook hash is banned: a deliberate new upload with a new request key works.
REQUEST_KEYS = {
    "operations_opening_import_batches": ("created_by", "request_key"),
    "sales_order_approvals": ("requester_id", "submission_token"),
    "sales_order_line_changes": ("requester_id", "submission_token"),
    "delivery_requests": ("requested_by_user_id", "celiac_submission_key"),
    "auto_allocation_drafts": (None, "submission_key"),
    "warehouse_holding_actions": ("actor_id", "idempotency_key"),
    "transfer_out_returns": ("created_by", "idempotency_key"),
    "purchase_orders": (None, "creation_request_key"),
    "erp_email_messages": (None, "idempotency_key"),
}
RETIRED_ROOTS = frozenset((
    "operations_orders", "operations_order_lines", "delivery_requests", "inventory_receipts",
    "inbound_receipts", "inbound_receipt_lines", "warehouse_receipts", "transfer_outs",
    "transfer_out_returns", "operations_bookings", "warehouse_stock_holdings",
    "purchase_orders", "purchase_order_lines", "invoices", "invoice_lines",
    "tasks", "shipments", "factory_order_requests", "erp_email_messages",
    "life_customer_orders", "life_receipt_acknowledgements",
)) | frozenset(REQUEST_KEYS)

# These two real cycles are nullable historical pointers. They are cleared only
# on rows that will be deleted in the same transaction, after every gate passes.
CYCLE_BREAKS = (
    ("warehouse_receipts", "inventory_receipt_id"),
    ("transfer_out_replacement_original_lines", "operations_booking_id"),
)


class CompleteResetError(ValueError):
    def __init__(self, message, *, code="RESET_SCOPE_CONFLICT"):
        super().__init__(message)
        self.code = code


def scope_tables():
    return sorted(SCOPED_TABLES | SELECTIVE_TABLES)


def _connection(session):
    return session.connection() if hasattr(session, "connection") else session


def _reflection(session):
    conn = _connection(session)
    names = inspect(conn).get_table_names(schema="public")
    meta = MetaData()
    # Reflection discovers *all* incoming dependencies, including extensions not
    # known to this release. Never infer permission from CASCADE / SET NULL.
    meta.reflect(bind=conn, schema="public", only=names, resolve_fks=True)
    return {table.name: table for table in meta.tables.values() if table.schema in (None, "public")}


def _criteria(tables):
    """Only explicitly owned business records, never Master/Admin rows.

    Shared message stores contain both admin/system and business rows. All
    child predicates select by the canonical parent ID; references never use
    display text or a guessed business relationship.
    """
    criteria = {name: true() for name in SCOPED_TABLES if name in tables}
    if 'notifications' in tables:
        n = tables['notifications']
        criteria['notifications'] = or_(
            n.c.source_type.in_(tuple(OWNED_SOURCES)),
            n.c.task_id.is_not(None), n.c.task_message_id.is_not(None),
            n.c.operations_order_id.is_not(None))
    if 'notification_email_deliveries' in tables:
        e = tables['notification_email_deliveries']
        # An email-only notification has no notification_id. Its event code
        # must therefore be classified independently; only explicit system/
        # security event prefixes are protected.
        business_email = ~or_(e.c.event_code.startswith('SYSTEM_'),
                               e.c.event_code.startswith('SECURITY_'),
                               e.c.event_code.startswith('ADMIN_'))
        if 'notifications' in criteria:
            n = tables['notifications']
            business_email = or_(business_email, e.c.notification_id.in_(
                select(n.c.id).where(criteria['notifications'])))
        criteria[e.name] = business_email
    if 'erp_email_messages' in tables:
        m = tables['erp_email_messages']
        # A genuine SYSTEM mail belongs to administration. Procurement and
        # notification messages are business transactions, and must go.
        criteria[m.name] = m.c.purpose != 'SYSTEM'
        for name in ('erp_email_submissions', 'erp_email_attachments', 'erp_email_recipients'):
            if name in tables:
                criteria[name] = tables[name].c.message_id.in_(
                    select(m.c.id).where(criteria[m.name]))
    return criteria


def _json_default(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat() if value.tzinfo else value.isoformat()
    if isinstance(value, date): return value.isoformat()
    if isinstance(value, (Decimal, UUID)): return str(value)
    if isinstance(value, (bytes, memoryview)): return {"bytes_sha256": hashlib.sha256(bytes(value)).hexdigest(), "size": len(value)}
    raise TypeError(type(value).__name__)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=_json_default)


def _ref(row, name):
    for column in ("reference", "request_ref", "operations_ref", "external_po_number", "inventory_ref",
                   "receipt_ref", "inbound_ref", "shipment_ref", "dispatch_ref", "transfer_ref", "return_ref", "booking_ref", "holding_ref",
                   "draft_ref", "activity_ref", "invoice_number", "po_ref", "event_id"):
        if row.get(column): return str(row[column])
    return f"{name} #{row.get('id', row.get('key', 'record'))}"


def _parent(row):
    for col in ("delivery_request_id", "request_id", "operations_order_id", "operations_entry_id",
                "inbound_receipt_id", "inventory_receipt_id", "warehouse_receipt_id", "shipment_id", "shipment_line_id", "booking_id",
                "offer_id", "holding_id", "batch_id", "transfer_out_id", "return_id"):
        if row.get(col) is not None: return f"{col}: {row[col]}"
    return ""


def _fingerprint(session, table, predicate=true(), *, collect=False):
    pk = list(table.primary_key.columns)
    statement = select(table).where(predicate).order_by(*(pk or list(table.columns)))
    digest = hashlib.sha256()
    count, records = 0, []
    rows = session.execute(statement.execution_options(yield_per=1000)).mappings()
    for row in rows:
        value = dict(row)
        digest.update(_canonical(value).encode()); digest.update(b"\n")
        count += 1
        if collect:
            records.append(dict(module=TABLE_MODULE.get(table.name, "Notifications"), entity_type=table.name,
                reference=_ref(value, table.name), parent_reference=_parent(value), record_count=1,
                action="Delete", dependency_status="Included", id=value.get("id")))
    return {"record_count": count, "sha256": digest.hexdigest()}, records


def _block(code, name, row, reason, resolution, *, related=""):
    return {"code": code, "entity_type": name, "reference": _ref(row, name),
            "record_id": row.get("id"), "related_reference": related, "reason": reason,
            "message": reason, "resolution": resolution, "status": str(row.get("status", row.get("state", "BLOCKED")))}


def _foreign_blocks(session, tables, criteria):
    blockers, graph = [], []
    for name, table in sorted(tables.items()):
        for fk in sorted(table.foreign_key_constraints, key=lambda f: str(f.name)):
            parent = next(iter(fk.elements)).column.table
            if parent.name not in criteria: continue
            join = and_(*(element.parent == element.column for element in fk.elements))
            # A shared notification table is only partially owned. Its preserved
            # rows count as external even though other rows are in this reset.
            outside = ~criteria[name] if name in criteria else true()
            query = select(table).where(outside, exists(select(1).select_from(parent).where(join, criteria[parent.name])))
            linked = session.execute(query).mappings().all()
            graph.append({"child": name, "parent": parent.name, "constraint": fk.name,
                          "columns": [e.parent.name for e in fk.elements],
                          "classification": "Included" if name in criteria else "Preserved / checked",
                          "external_rows": len(linked)})
            for row in linked:
                # A reviewed Admin reversal is preserved by archiving the
                # original business target into its new immutable JSON field
                # and clearing only the nullable external FK, in the SAME
                # reset transaction. Without the schema migration, fail closed.
                if (name == 'admin_action_reversals' and parent.name in
                        ('purchase_orders', 'warehouse_stock_holdings') and
                        'retired_business_target' in table.c):
                    graph[-1]['classification'] = 'Admin reversal reference archived in reset'
                    continue
                vals = ", ".join(f"{e.parent.name}={row[e.parent.name]}" for e in fk.elements)
                blockers.append(_block("PROTECTED_REFERENCE", name, row,
                    f"Protected {name} references {parent.name} ({vals}). Deletion would break retained history.",
                    "Resolve the protected dependency in its authorized owning workflow. This reset cannot detach or delete it.",
                    related=f"{parent.name}: {vals}"))
    return blockers, graph


def _expected_reference_blocks(tables, criteria):
    """A dropped protected FK must never turn financial evidence into an orphan.

    Reflected constraints find extensions, while canonical model constraints
    establish the minimum protected relationship shape this release expects.
    Compare endpoints/columns rather than constraint names or cascade options:
    existing constraint names may differ, and neither cascade option grants
    permission to remove a protected row.
    """
    def signature(fk):
        elements = tuple(fk.elements)
        parent = elements[0].column.table
        return (parent.schema or "public", parent.name,
                tuple((e.parent.name, e.column.name) for e in elements))

    blockers = []
    for model in sorted(db.metadata.tables.values(), key=lambda t: t.fullname):
        if model.schema not in (None, "public") or model.name in criteria:
            continue
        actual = tables.get(model.name)
        if actual is None:
            # Some models are defined in the common code but installed only
            # by Sierra Life migrations. Missing models are not Healthcare FKs.
            continue
        present = {signature(fk) for fk in actual.foreign_key_constraints} if actual is not None else set()
        for fk in sorted(model.foreign_key_constraints, key=lambda f: str(f.name)):
            expected = signature(fk)
            if expected[0] != "public" or expected[1] not in criteria or expected in present:
                continue
            columns = ", ".join(local for local, _ in expected[2])
            blockers.append(_block("PROTECTED_REFERENCE_SCHEMA_MISMATCH", model.name, {},
                f"The protected {model.name} relationship ({columns}) to {expected[1]} is missing or changed in the installed schema.",
                "Repair the canonical protected relationship through the reviewed forward migration process before reset. Do not detach retained business evidence.",
                related=expected[1]))
    return blockers


def _business_blocks(session, tables, criteria):
    """Only independently in-flight external operations block a full reset.

    An ordinary Procurement PO, Shipment, Receipt, Sales Order, Booking,
    Hold, Invoice or Delivery Request is in the same deletion graph and is
    never a blocker merely because it exists or references another included
    transaction. Intercompany transmission and external email delivery can
    outlive the transaction, so their active outcomes must be resolved first.
    """
    blockers = []
    if 'invoices' in tables:
        count = int(session.scalar(select(func.count()).select_from(tables['invoices'])) or 0)
        if count:
            from .retention_0200 import verify_retention_evidence
            instance = str(session.scalar(text("SELECT instance_id::text FROM public.apex_database_identity WHERE id=1")))
            evidence = verify_retention_evidence(instance, required=True)
            if not evidence.get('verified_artifact'):
                blockers.append(_block('FINANCIAL_RETENTION_EVIDENCE_REQUIRED', 'invoices', {},
                    evidence.get('reason') or 'Financial retention evidence is unavailable.',
                    'Obtain a legitimate approved retention/archival plan and a private, checksum-verified archival artifact before proceeding. No legal clearance is inferred from a checkbox or from the backup alone.'))
    if 'intercompany_outbox' in tables:
        t = tables['intercompany_outbox']
        for row in session.execute(select(t).where(t.c.acknowledged_at.is_(None))).mappings():
            blockers.append(_block('INTERCOMPANY_PENDING', t.name, row,
                'An intercompany event is awaiting its acknowledged outcome.',
                'Finish signed intercompany reconciliation before reset. Its durable inbox/outbox identity must be preserved.',
                related=str(row.get('stream', ''))))
    if 'operations_opening_import_batches' in tables:
        t = tables['operations_opening_import_batches']
        active = or_(t.c.state.in_(('QUEUED','VALIDATING','REVALIDATING','COMMIT_QUEUED','COMMITTING')),
                     t.c.lease_token.is_not(None), t.c.job_operation.is_not(None))
        for row in session.execute(select(t).where(active)).mappings():
            blockers.append(_block('IMPORT_IN_FLIGHT', t.name, row,
                'A business import is actively executing or still owns a worker lease.',
                'Stop and reconcile the actual import worker before reset; do not discard an in-flight external write.'))
    if 'operations_import_workers' in tables:
        t = tables['operations_import_workers']
        for row in session.execute(select(t).where(or_(t.c.current_batch_id.is_not(None),t.c.lease_token.is_not(None)))).mappings():
            blockers.append(_block('IMPORT_WORKER_IN_FLIGHT', t.name, row,
                'A worker still owns an active business import.',
                'Finish or safely stop the existing worker and rerun diagnostics.'))
    if 'notification_email_deliveries' in criteria:
        t = tables['notification_email_deliveries']
        for row in session.execute(select(t).where(criteria[t.name], t.c.status == 'SENDING')).mappings():
            blockers.append(_block('EMAIL_IN_FLIGHT', t.name, row,
                'An external operational notification is being sent.',
                'Resolve the email sender outcome before deleting its local evidence.'))
    if 'erp_email_messages' in criteria:
        t = tables['erp_email_messages']
        for row in session.execute(select(t).where(criteria[t.name], t.c.status.in_(('SENDING','UNKNOWN')))).mappings():
            blockers.append(_block('ERP_EMAIL_IN_FLIGHT', t.name, row,
                'An ERP email is sending or has an unknown external delivery result.',
                'Reconcile the provider result before removing the business email record.'))
    return blockers


def _external_schema_blocks(session, tables, criteria):
    """Fail closed on unreviewed custom-schema data and cross-schema cascades."""
    connection = _connection(session)
    inspector = inspect(connection)
    blockers, retained = [], []
    for schema in sorted(inspector.get_schema_names()):
        if schema == "public" or schema == "information_schema" or schema.startswith("pg_"):
            continue
        for name in sorted(inspector.get_table_names(schema=schema)):
            table = Table(name, MetaData(), schema=schema, autoload_with=connection, resolve_fks=False)
            label = schema + "." + name
            count = int(session.scalar(select(func.count()).select_from(table)) or 0)
            retained.append(dict(entity_type=label, module="Protected external schema", record_count=count,
                                 action="Preserve", dependency_status="Outside reviewed Healthcare operational ownership"))
            if count:
                blockers.append(_block("UNCLASSIFIED_EXTERNAL_SCHEMA", label, {},
                    f"Populated {label} lies outside this release's reviewed operational ownership.",
                    "Review custom-schema business ownership and financial dependencies before enabling this scope."))
            for fk in inspector.get_foreign_keys(name, schema=schema):
                if fk.get("referred_schema") not in (None, "public") or fk["referred_table"] not in criteria:
                    continue
                parent_name = fk["referred_table"]
                parent = tables[parent_name]
                joins = and_(*(table.c[local] == parent.c[remote] for local, remote in
                               zip(fk["constrained_columns"], fk["referred_columns"], strict=True)))
                query = select(table).where(exists(select(1).select_from(parent).where(joins, criteria[parent_name])))
                for row in session.execute(query).mappings():
                    blockers.append(_block("PROTECTED_CROSS_SCHEMA_REFERENCE", label, row,
                        f"Protected {label} references included {parent_name}; its foreign-key action must not erase or detach it.",
                        "Resolve through the protected module's authorized workflow; do not disable the constraint.",
                        related=parent_name))
    return blockers, retained


def _temporary_preview_impact():
    """Inventory import previews are disposable files, not booked stock."""
    from pathlib import Path
    from flask import current_app, has_app_context
    if not has_app_context(): return []
    directory = Path(current_app.instance_path) / "healthcare" / "inventory_import_previews"
    if not directory.is_dir(): return []
    rows = []
    for path in sorted(directory.glob("*.json")):
        if path.is_symlink() or not path.is_file(): continue
        stat = path.stat()
        rows.append(dict(entity_type="Temporary Inventory import preview",
            reference="Preview " + hashlib.sha256(path.name.encode()).hexdigest()[:12],
            record_count=1, byte_count=stat.st_size,
            action="Invalidate by completed reset generation; temporary preview is not a business record",
            dependency_status="Cache only; no stock reservation"))
    return rows


def diagnose_complete(session):
    """Read-only full graph/digest; common diagnostics adds stock and identity."""
    tables = _reflection(session)
    criteria = _criteria(tables)
    blockers = []
    required = {'purchase_orders', 'purchase_order_lines', 'operations_orders', 'invoices',
                'invoice_lines', 'shipments', 'warehouse_receipts', 'inventory_receipts',
                'delivery_requests', 'tasks', 'users', 'audit_events', 'reference_counters'}
    missing = sorted(required - tables.keys())
    for name in missing:
        blockers.append(_block("MISSING_SCOPE_TABLE", name, {},
            f"The installed schema is missing required {name}.", "Apply the reviewed Healthcare migrations before reset."))
    fingerprints, records, impact = {}, [], []
    for name, predicate in sorted(criteria.items()):
        fingerprint, rows = _fingerprint(session, tables[name], predicate, collect=True)
        fingerprints[name] = fingerprint; records.extend(rows)
        impact.append(dict(module=TABLE_MODULE.get(name, "Notifications"), entity_type=name,
                           record_count=fingerprint["record_count"], action="Delete",
                           dependency_status="Included"))
    foreign, graph = _foreign_blocks(session, tables, criteria)
    blockers.extend(foreign); blockers.extend(_expected_reference_blocks(tables, criteria))
    blockers.extend(_business_blocks(session, tables, criteria))
    external_blockers, external_preserved = _external_schema_blocks(session, tables, criteria)
    blockers.extend(external_blockers)
    # Fail closed for populated, unknown extension tables. In particular, a new
    # soft-linked operational store cannot be accidentally left outside scope.
    model_names = set(db.metadata.tables)
    infrastructure = {"alembic_version", "apex_database_identity", "alembic_version_life"}
    unknown = sorted(set(tables) - EXPECTED_MODELS - infrastructure)
    # A known ORM table without a reviewed owner must not silently turn into
    # a protected or clearable business store after an application update.
    unclassified_models = sorted(model_names - EXPECTED_MODELS - infrastructure)
    for name in unclassified_models:
        blockers.append(_block('UNCLASSIFIED_MODEL', name, {},
            'A registered model has no reviewed Master/Admin/Business owner in this release.',
            'Update and test the explicit ownership manifest before resetting.'))
    preserved = list(external_preserved)
    for name, table in sorted(tables.items()):
        if name in SCOPED_TABLES: continue
        if name in SELECTIVE_TABLES and not (name in criteria): continue
        pred = ~criteria[name] if name in criteria else true()
        count = session.scalar(select(func.count()).select_from(table).where(pred)) or 0
        preserved.append(dict(entity_type=name,
                              module=PRESERVED_OWNERS.get(name, 'Preserved Admin/System'),
                              record_count=int(count), action="Preserve", dependency_status="Master/Admin/System or retained shared-table rows"))
        if name in unknown:
            blockers.append(_block("UNCLASSIFIED_SCHEMA", name, {},
                f"Populated table {name} has no reviewed ownership classification in this release.",
                "Classify this installed table explicitly as Master/Admin or Business, then test the updated manifest."))
    # Capture only relevant integration metadata in the scope digest; permanent
    # inbox/outbox/mapping records themselves remain unchanged.
    integration = {}
    for name in ("intercompany_inbox", "intercompany_outbox", "intercompany_mappings", "intercompany_streams"):
        if name in tables: integration[name] = _fingerprint(session, tables[name])[0]
    from .retention_0200 import verify_retention_evidence
    invoice_count = int(session.scalar(select(func.count()).select_from(tables['invoices'])) or 0) if 'invoices' in tables else 0
    identity = session.scalar(text("SELECT instance_id::text FROM public.apex_database_identity WHERE id=1"))
    retention = verify_retention_evidence(str(identity), required=invoice_count > 0)
    attachments = _temporary_preview_impact()
    if "operations_opening_import_batches" in tables:
        b, c = tables["operations_opening_import_batches"], tables["operations_import_file_chunks"]
        query = select(b.c.id, b.c.reference, b.c.file_name, func.count(c.c.id).label("chunks"),
                       func.coalesce(func.sum(func.octet_length(c.c.content)), 0).label("bytes")).outerjoin(c, c.c.batch_id == b.c.id).group_by(b.c.id)
        for row in session.execute(query).mappings():
            if row["chunks"]:
                attachments.append(dict(entity_type="Sales Order import workbook", reference=row["reference"],
                    file_name=row["file_name"], record_count=int(row["chunks"]), byte_count=int(row["bytes"]),
                    action="Delete database-owned import chunks after verified full backup", dependency_status="Included"))
    aliases = [
        dict(module="My Delivery Requests", entity_type="delivery_requests (authorized view)",
             record_count=fingerprints.get("delivery_requests", {}).get("record_count", 0), action="Cleared with canonical requests", dependency_status="Same records; not counted twice"),
        dict(module="Delivery Schedule", entity_type="Sales lines / bookings / Delivery Requests (canonical projection)",
             record_count=sum(fingerprints.get(t, {}).get("record_count", 0) for t in ("operations_order_lines", "operations_bookings", "delivery_requests")),
             action="Clear all source rows", dependency_status="Projection; not counted twice"),
    ]
    blockers.sort(key=lambda b: (b["code"], b["entity_type"], str(b.get("record_id")), b["reason"]))
    graph.sort(key=lambda g: (g["child"], g["parent"], str(g["constraint"])))
    attachments.sort(key=lambda a: a["reference"])
    payload = {"mode": COMPLETE_OPERATIONS, "scope_version": SCOPE_VERSION, "tables": fingerprints,
               "graph": graph, "blockers": blockers, "integration": integration, "attachments": attachments, "financial_retention": retention}
    return {"module_impact": impact + aliases, "records": records, "preserved": preserved,
            "attachments": attachments, "blockers": blockers, "dependency_graph": graph,
            "digest_payload": payload, "scope_fingerprint": hashlib.sha256(_canonical(payload).encode()).hexdigest(),
            "record_count": sum(x["record_count"] for x in fingerprints.values()),
            "retention_evidence": retention,
            "document_note": "DRQ, Warehouse, Transfer and ASN reports are generated from canonical rows. Business email attachments and source workbooks are included by ID; external file archives and legally required invoice retention require independent review."}


def _deletion_order(tables, criteria):
    """Child-first topological order; only reviewed nullable cycles may break."""
    edges = {name: set() for name in criteria}
    break_set = set(CYCLE_BREAKS)
    for name in edges:
        for fk in tables[name].foreign_key_constraints:
            if any((name, e.parent.name) in break_set for e in fk.elements): continue
            parent = next(iter(fk.elements)).column.table.name
            if parent in edges and parent != name: edges[name].add(parent)
    order = []
    while edges:
        parents = set().union(*edges.values())
        ready = sorted(set(edges) - parents)
        if not ready:
            raise CompleteResetError("The installed operational foreign-key graph contains an unreviewed cycle. No deletion is permitted.", code="UNREVIEWED_DEPENDENCY_CYCLE")
        for name in ready:
            order.append(name); del edges[name]
    return order


def _retire(session, tables, run):
    from .models import InventoryResetRetiredSource
    target = InventoryResetRetiredSource.__table__
    sources = sorted(RETIRED_ROOTS | {"purchase_order_dispatches", "shipments"})
    criteria = _criteria(tables)
    for name in sources:
        if name not in tables: continue
        table = tables[name]
        predicate = criteria.get(name, true())  # Dispatches are protected and retained as retired integration sources.
        for rows in session.execute(select(table).where(predicate).order_by(table.c.id).execution_options(yield_per=1000)).mappings().partitions(1000):
            values = []
            for row in rows:
                key = None
                if name in REQUEST_KEYS:
                    actor, token = REQUEST_KEYS[name]
                    if row.get(token): key = (str(row[actor]) + ":" if actor else "") + str(row[token])
                values.append(dict(run_id=run.id, source_table=name, source_id=row["id"], source_key=key,
                    snapshot={"reference": _ref(row, name), "reset_mode": COMPLETE_OPERATIONS}))
            if values: session.execute(insert(target).values(values).on_conflict_do_nothing())


def _archive_admin_reversals(session, tables, run):
    """Preserve Admin reversal audits while clearing only their business links.

    No Admin row is deleted, and referenced transaction identity is snapshotted
    before deleting the canonical business parent. The reviewed 0200 constraint
    permits archived targets and forbids them for active live references.
    """
    if 'admin_action_reversals' not in tables:
        return 0
    admin = tables['admin_action_reversals']
    if 'retired_business_target' not in admin.c:
        raise CompleteResetError('The Admin reversal archive migration is missing.', code='ADMIN_ARCHIVE_SCHEMA_MISSING')
    changed = 0
    for row in session.execute(select(admin).where(or_(admin.c.purchase_order_id.is_not(None),
                                                  admin.c.holding_id.is_not(None)))).mappings():
        po_id, holding_id = row.get('purchase_order_id'), row.get('holding_id')
        source = 'purchase_orders' if po_id is not None else 'warehouse_stock_holdings'
        source_id = po_id if po_id is not None else holding_id
        if source not in tables:
            raise CompleteResetError('Admin reversal references an unavailable business table.')
        target = tables[source]
        original = session.execute(select(target).where(target.c.id == source_id)).mappings().one_or_none()
        if original is None:
            raise CompleteResetError('Admin reversal references a missing business record; reset cannot archive it safely.')
        if row.get('retired_business_target') is not None:
            raise CompleteResetError('Admin reversal has conflicting old and archived references.')
        snapshot = {'target_table': source, 'original_id': int(source_id),
                    'original_reference': _ref(original, source),
                    'reset_reference': run.reset_ref, 'reset_run_id': int(run.id)}
        session.execute(update(admin).where(admin.c.id == row['id']).values({
            'purchase_order_id': None, 'holding_id': None,
            'retired_business_target': snapshot}))
        changed += 1
    return changed


def execute_complete(session, run, diagnostic):
    """Delete the exact reviewed graph inside the caller's locked transaction."""
    tables = _reflection(session); criteria = _criteria(tables)
    if diagnostic.get("blockers"):
        raise CompleteResetError("Protected dependencies must be resolved before Complete Operational Reset.")
    current = diagnose_complete(session)
    expected = diagnostic.get("scope_fingerprint")
    if expected and expected != current["scope_fingerprint"]:
        raise CompleteResetError("Operational data changed after preview. Run the diagnostic and backup verification again.", code="STALE_RESET_SNAPSHOT")
    if current["blockers"]: raise CompleteResetError("A new protected dependency blocks this reset.")
    order = _deletion_order(tables, criteria)
    # Preserve all Master/Admin state; the one reviewed Admin reversal table
    # may have a business pointer archived before its transaction is deleted.
    # Admin security audit and run evidence append legitimately.
    excluded = {"inventory_reset_runs", "inventory_reset_backups", "inventory_reset_retired_sources", "audit_events", "reference_counters", "admin_action_reversals"}
    reversal_count = (int(session.scalar(select(func.count()).select_from(tables['admin_action_reversals'])) or 0)
                      if 'admin_action_reversals' in tables else 0)
    protected = {name: _fingerprint(session, table, ~criteria[name] if name in criteria else true())[0]
                 for name, table in tables.items()
                 if name not in SCOPED_TABLES and name not in excluded}
    # Snapshot selected row counts BEFORE parent deletion. Some selective
    # predicates reference another deletable parent. Compare actual DELETE
    # row counts to these captured counts to detect selection drift.
    expected_deletes = {name: int(session.scalar(select(func.count()).select_from(tables[name]).where(predicate)) or 0)
                        for name, predicate in criteria.items()}
    _retire(session, tables, run)
    archived_reversals = _archive_admin_reversals(session, tables, run)
    # Common executor sets this too; the transaction-local value is checked by
    # guards against a RUNNING, full-scope run, never accepted as a boolean flag.
    session.execute(text("SELECT set_config('apex.reset_run_id', :run, true)"), {"run": str(run.id)})
    for name, column in CYCLE_BREAKS:
        t = tables[name]
        if column not in t.c or not t.c[column].nullable:
            raise CompleteResetError("A reviewed nullable operational cycle no longer matches the schema.")
        session.execute(update(t).where(criteria[name], t.c[column].is_not(None)).values({column: None}))
    deleted = {}
    for name in order:
        result = session.execute(delete(tables[name]).where(criteria[name]))
        deleted[name] = int(result.rowcount)
    remaining = {name: int(session.scalar(select(func.count()).select_from(tables[name]).where(predicate)) or 0)
                 for name, predicate in criteria.items()}
    if any(remaining.values()) or any(deleted[name] != expected_deletes[name] for name in expected_deletes):
        raise CompleteResetError("Post-reset verification found remaining scoped operational records. The transaction must roll back.", code="RESET_VERIFICATION_FAILED")
    for name, before in protected.items():
        after = _fingerprint(session, tables[name], ~criteria[name] if name in criteria else true())[0]
        if before != after:
            raise CompleteResetError(f"Protected {name} changed during reset. The transaction must roll back.", code="PROTECTED_DATA_CHANGED")
    if 'admin_action_reversals' in tables and int(session.scalar(
            select(func.count()).select_from(tables['admin_action_reversals'])) or 0) != reversal_count:
        raise CompleteResetError('Administrative reversal history changed unexpectedly; the transaction must roll back.')
    session.expire_all()
    return {"mode": COMPLETE_OPERATIONS, "archived_admin_reversal_references": archived_reversals, "deleted_by_entity": deleted, "deleted_records": sum(deleted.values()),
            "remaining_by_entity": remaining, "verified_zero": True, "protected_data_verified": True,
            "adjustment_records": 0, "documents": current["attachments"],
            "cache_result": "Canonical Healthcare business rows removed; request-local projections expire and cache generation advances on committed reset.",
            "integration_result": "Signed intercompany inbox/outbox/stream/mapping evidence retained for replay rejection; all Healthcare business mirror rows included."}


def complete_guard_sql():
    return f"""
        CREATE OR REPLACE FUNCTION apex_operational_reset_fence_0197() RETURNS trigger
        LANGUAGE plpgsql AS $reset$
        DECLARE latest timestamptz; candidate jsonb; request_identity text; actor_column text;
                token_column text; reset_id bigint; owned_reset boolean := false; v_source_id bigint;
        BEGIN
          PERFORM pg_advisory_xact_lock_shared({RESET_LOCK_KEY});
          BEGIN reset_id := nullif(current_setting('apex.reset_run_id', true), '')::bigint;
          EXCEPTION WHEN invalid_text_representation THEN reset_id := NULL; END;
          IF reset_id IS NOT NULL THEN
            SELECT EXISTS(SELECT 1 FROM inventory_reset_runs WHERE id=reset_id
              AND workspace='healthcare' AND mode='COMPLETE_OPERATIONS' AND status='RUNNING') INTO owned_reset;
          END IF;
          SELECT max(completed_at) INTO latest FROM inventory_reset_runs
            WHERE workspace='healthcare' AND mode='COMPLETE_OPERATIONS' AND status='COMPLETED';
          IF NOT owned_reset AND latest IS NOT NULL AND transaction_timestamp() < latest THEN
            RAISE EXCEPTION 'Healthcare operations changed during maintenance. Refresh and retry the current authorized operation.' USING ERRCODE='40001';
          END IF;
          IF TG_OP='DELETE' THEN RETURN OLD; END IF;
          candidate := to_jsonb(NEW);
          IF NOT owned_reset AND TG_OP='INSERT' AND EXISTS(SELECT 1 FROM inventory_reset_retired_sources
            WHERE source_table=TG_TABLE_NAME AND source_id=(candidate->>'id')::bigint) THEN
            RAISE EXCEPTION 'This historical operation was retired by an authorized Healthcare reset.' USING ERRCODE='23514';
          END IF;
          IF NOT owned_reset AND TG_OP='INSERT' AND TG_NARGS=2 THEN
            actor_column := TG_ARGV[0]; token_column := TG_ARGV[1];
            request_identity := CASE WHEN actor_column='' THEN '' ELSE (candidate->>actor_column)||':' END || (candidate->>token_column);
            IF request_identity IS NOT NULL AND EXISTS(SELECT 1 FROM inventory_reset_retired_sources
                WHERE source_table=TG_TABLE_NAME AND source_key=request_identity) THEN
              RAISE EXCEPTION 'This earlier submission was retired by Healthcare reset. Start a fresh authorized operation.' USING ERRCODE='23514';
            END IF;
          END IF;
          IF NOT owned_reset AND TG_OP='INSERT' AND TG_TABLE_NAME='shipments' THEN
            v_source_id := nullif(candidate->>'dispatch_id','')::bigint;
            IF v_source_id IS NOT NULL AND EXISTS(SELECT 1 FROM inventory_reset_retired_sources
                WHERE source_table='purchase_order_dispatches' AND inventory_reset_retired_sources.source_id=v_source_id) THEN
              RAISE EXCEPTION 'This pre-reset Procurement dispatch was already retired by Healthcare reset. A historical shipment must not be recreated.' USING ERRCODE='23514';
            END IF;
          END IF;
          IF NOT owned_reset AND TG_OP='INSERT' AND TG_TABLE_NAME IN ('warehouse_receipts','inbound_receipts','inventory_receipts') THEN
            v_source_id := nullif(candidate->>'dispatch_id','')::bigint;
            IF v_source_id IS NOT NULL AND EXISTS(SELECT 1 FROM inventory_reset_retired_sources
                WHERE source_table='purchase_order_dispatches' AND inventory_reset_retired_sources.source_id=v_source_id) THEN
              RAISE EXCEPTION 'This pre-reset dispatch is historical and cannot repost stock. Use a new authorized dispatch.' USING ERRCODE='23514';
            END IF;
            v_source_id := nullif(candidate->>'shipment_id','')::bigint;
            IF v_source_id IS NOT NULL AND EXISTS(SELECT 1 FROM inventory_reset_retired_sources
                WHERE source_table='shipments' AND inventory_reset_retired_sources.source_id=v_source_id) THEN
              RAISE EXCEPTION 'This pre-reset shipment is historical and cannot repost stock. Use a new authorized shipment.' USING ERRCODE='23514';
            END IF;
          END IF;
          RETURN NEW;
        END $reset$
    """


def install_complete_guards(connection):
    """Forward-migration DDL only; never runs a reset or deletes business data."""
    quote = connection.dialect.identifier_preparer.quote
    names = set(inspect(connection).get_table_names(schema="public"))
    required = {"inventory_reset_runs", "inventory_reset_retired_sources", "purchase_orders", "operations_orders", "invoices"}
    if missing := required - names:
        raise RuntimeError("Operational reset migration requires the complete Healthcare schema: " + ", ".join(sorted(missing)))
    connection.execute(text(complete_guard_sql()))
    for name in sorted(SCOPED_TABLES | SELECTIVE_TABLES):
        trigger = quote("trg_reset_fence_0197")
        connection.execute(text(f"DROP TRIGGER IF EXISTS {trigger} ON public.{quote(name)}"))
        args = REQUEST_KEYS.get(name)
        params = ""  # args are constant identifiers, never input
        if args: params = "'" + (args[0] or "") + "','" + args[1] + "'"
        connection.execute(text(f"CREATE TRIGGER {trigger} BEFORE INSERT OR UPDATE OR DELETE ON public.{quote(name)} "
                                f"FOR EACH ROW EXECUTE FUNCTION apex_operational_reset_fence_0197({params})"))


def verify_complete_guards(connection):
    installed = set(connection.execute(text("""SELECT c.relname FROM pg_trigger t
        JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_proc p ON p.oid=t.tgfoid WHERE NOT t.tgisinternal AND n.nspname='public'
        AND t.tgname='trg_reset_fence_0197' AND t.tgenabled='O'
        AND p.proname='apex_operational_reset_fence_0197' AND t.tgtype=31""")).scalars())
    present = set(inspect(connection).get_table_names(schema='public'))
    missing = ((SCOPED_TABLES | SELECTIVE_TABLES) & present) - installed
    body = connection.scalar(text("SELECT prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname='apex_operational_reset_fence_0197' AND p.pronargs=0"))
    expected = complete_guard_sql().split("$reset$")[1].strip()
    if missing or not isinstance(body, str) or body.strip() != expected:
        raise CompleteResetError("Healthcare operational reset guards are missing or disabled. Apply/repair the forward migration.", code="RESET_GUARDS_UNAVAILABLE")
    return True
