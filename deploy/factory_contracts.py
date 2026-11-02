"""Cloud-compatible validation for the authentic 0119--0122 migrations.

Reuses the new source's reviewed schema/projection contracts without invoking
its loopback-only updater or replacing the existing cloud migration history.
"""
from __future__ import annotations
from functools import lru_cache
import importlib.util
from types import SimpleNamespace
import sqlalchemy as sa
from deploy.source_check import ROOT

FACTORY_PROCUREMENT = "20261101_0119_factory"
SIERRA_RESTORATION = "20261102_0120_sierra"
FACTORY_INTERNAL = "20261102_0121_factory"
FACTORY_REQUESTER = "20261102_0122_requester"
FACTORY_FILES = {
    FACTORY_PROCUREMENT: "20261101_0119_factory_procurement.py",
    SIERRA_RESTORATION: "20261102_0120_sierra_restoration.py",
    FACTORY_INTERNAL: "20261102_0121_factory_internal.py",
    FACTORY_REQUESTER: "20261102_0122_requester_approval.py",
}

class FactoryHistory:
    def get_revision(self, revision):
        return SimpleNamespace(revision=revision, module=load_contract(revision))

@lru_cache(maxsize=4)
def load_contract(revision):
    filename = FACTORY_FILES[revision]
    path = ROOT / "migrations/versions" / filename
    spec = importlib.util.spec_from_file_location("apex_cloud_contract_" + revision, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if module.revision != revision:
        raise RuntimeError("Migration contract identity differs from the checked manifest.")
    return module

def factory_procurement_precheck(connection, history, *, applied, verify_backfill=False, local_dispatch=False):
    """Validate the frozen119 normalized schema and approved constraint revisions."""
    revision = history.get_revision(FACTORY_PROCUREMENT)
    problems = revision.module.precheck(connection, applied=applied, verify_backfill=verify_backfill)
    if local_dispatch:
        #121 replaces exactly this119 check to add a real LOCAL Dispatch-line
        #source. Its complete replacement is verified by121's own precheck.
        superseded = "119 required check missing/wrong: warehouse_receipts.ck_warehouse_receipts_canonical_source"
        problems = [problem for problem in problems if problem != superseded]
    return problems

def factory_internal_catalog_problems(connection, history):
    """Check physical enforcement for exactly the reviewed 0121 additions.

    Reflection verifies definitions, but a matching FK/CHECK can be NOT VALID
    and a matching index can cover only a predicate. Neither is an acceptable
    substitute for the validated canonical relationships and complete indexes.
    The hash-verified migration stays unchanged; older unrelated constraints
    and indexes are outside this additive catalog check.
    """
    if connection.dialect.name != "postgresql":
        return ["121 physical integrity requires the centralized PostgreSQL database."]
    internal = history.get_revision(FACTORY_INTERNAL).module
    new_tables = frozenset(internal.NEW_TABLE_CONTRACT)
    changed_constraints = {
        (table, name) for table, checks in internal.CHECKS.items() for name in checks
    } | {("warehouse_receipts", "fk_121_receipt_dispatch_line")}
    tables = tuple(sorted(new_tables | {table for table, _ in changed_constraints}))
    constraints_query = sa.text("""
        SELECT relation.relname AS table_name, definition.conname AS constraint_name,
               definition.contype, definition.convalidated,
               COALESCE((to_jsonb(definition)->>'conenforced')::boolean, TRUE) AS enforced,
               target_namespace.nspname AS target_schema, backing.relname AS backing_index
        FROM pg_constraint definition
        JOIN pg_class relation ON relation.oid=definition.conrelid
        JOIN pg_namespace namespace ON namespace.oid=relation.relnamespace
        LEFT JOIN pg_class target ON target.oid=definition.confrelid
        LEFT JOIN pg_namespace target_namespace ON target_namespace.oid=target.relnamespace
        LEFT JOIN pg_class backing ON backing.oid=definition.conindid
        WHERE namespace.nspname='public' AND relation.relname IN :tables
          AND definition.contype IN ('p','u','f','c')
    """).bindparams(sa.bindparam("tables", expanding=True))
    constraints = connection.execute(constraints_query, {"tables": tables}).mappings()
    required_indexes = {
        (table, name) for table, spec in internal.NEW_TABLE_CONTRACT.items()
        for name in spec["indexes"]
    } | {("warehouse_receipts", "ix_warehouse_receipts_dispatch_line_created")}
    problems = []
    for row in constraints:
        key = (row["table_name"], row["constraint_name"])
        if row["table_name"] not in new_tables and key not in changed_constraints:
            continue
        if not row["convalidated"] or not row["enforced"]:
            problems.append("121 constraint is not validated/enforced: " + ".".join(key))
        if row["contype"] == "f" and row["target_schema"] != "public":
            problems.append("121 canonical FK targets an unexpected schema: " + ".".join(key))
        if row["table_name"] in new_tables and row["contype"] in ("p", "u"):
            if row["backing_index"]:
                required_indexes.add((row["table_name"], row["backing_index"]))
            else:
                problems.append("121 primary/unique backing index is missing: " + ".".join(key))
    indexes_query = sa.text("""
        SELECT relation.relname AS table_name, index_relation.relname AS index_name,
               definition.indisvalid, definition.indisready, definition.indislive,
               definition.indexprs IS NULL AS plain_columns,
               definition.indpred IS NULL AS complete_index
        FROM pg_index definition
        JOIN pg_class relation ON relation.oid=definition.indrelid
        JOIN pg_namespace namespace ON namespace.oid=relation.relnamespace
        JOIN pg_class index_relation ON index_relation.oid=definition.indexrelid
        WHERE namespace.nspname='public' AND relation.relname IN :tables
    """).bindparams(sa.bindparam("tables", expanding=True))
    indexes = {
        (row["table_name"], row["index_name"]): row
        for row in connection.execute(indexes_query, {"tables": tables}).mappings()
    }
    for key in sorted(required_indexes):
        row = indexes.get(key)
        if row is None or not all(row[field] for field in (
                "indisvalid", "indisready", "indislive", "plain_columns", "complete_index")):
            problems.append("121 required index is missing, invalid or incomplete: " + ".".join(key))
    return problems

def sierra_preservation_expressions(history, *, alias="original"):
    """Expected values for exactly120's three authorized historical projections.

    Every other original column stays in the ordinary preservation fingerprint.
    This is not a table/column exclusion and cannot authorize arbitrary writes.
    Source history is hash-verified before this function is used.
    """
    if alias != "original":
        raise ValueError("The reviewed preservation projection requires its fixed table alias.")
    migration = history.get_revision(SIERRA_RESTORATION).module
    approved = {"purchase_order_lines": ("procurement_route",),
                "purchase_orders": ("issued_version",),
                "purchase_order_amendments": ("status",)}
    if migration.APPROVED_CHANGED_COLUMNS != approved or migration.NEW_TABLES or migration.ADDITIONS:
        raise ValueError("The0120 historical transformation contract differs from its reviewed scope.")
    issued = "CASE WHEN " + migration.PLACED_EVIDENCE_SQL + " THEN po.document_version ELSE po.issued_version END"
    return {
        "purchase_order_lines": {"procurement_route": """CASE WHEN EXISTS (
            SELECT 1 FROM public.purchase_orders po JOIN public.suppliers supplier ON supplier.id=po.supplier_id
            WHERE po.id=original.purchase_order_id AND supplier.name ILIKE '%sierra%'
        ) THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END"""},
        "purchase_orders": {"issued_version": "(SELECT " + issued + " FROM public.purchase_orders po WHERE po.id=original.id)"},
        "purchase_order_amendments": {"status": "CASE WHEN original.status='PREPARED' AND original.document_version <= (SELECT "
            + issued + " FROM public.purchase_orders po WHERE po.id=original.purchase_order_id) THEN 'ISSUED' ELSE original.status END"},
    }


def inspect_factory_schema(connection, manifest, revision):
    """Read-only, revision-aware checks; no snapshots or historical backfills at steady-state."""
    chain = manifest["chain"]
    position = chain.index(revision)
    since = lambda value: position >= chain.index(value)
    history = FactoryHistory()
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    problems = []

    def reject_future(module, label):
        found = set(module.NEW_TABLES) & tables
        if found:
            problems.append(label + " future tables exist below their revision: " + ", ".join(sorted(found)))
        for table, fields in module.ADDITIONS.items():
            if table in tables:
                present = {c["name"] for c in inspector.get_columns(table, schema="public")}
                if set(fields) & present:
                    problems.append(label + " future columns exist below their revision: " + table)

    proc = load_contract(FACTORY_PROCUREMENT)
    if since("20261101_0118_delivery_location"):
        problems.extend(factory_procurement_precheck(connection, history,
            applied=since(FACTORY_PROCUREMENT), local_dispatch=since(FACTORY_INTERNAL)))
    else:
        reject_future(proc, "119")

    sierra = load_contract(SIERRA_RESTORATION)
    if since(FACTORY_PROCUREMENT):
        problems.extend(sierra.precheck(connection, applied=since(SIERRA_RESTORATION)))
    else:
        for name in sierra.FUNCTION_BODIES:
            found = connection.execute(sa.text("SELECT EXISTS(SELECT 1 FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname=:name)"),
                {"name": name}).scalar_one()
            if found:
                problems.append("Future120 routing function exists below its revision: " + name)

    internal = load_contract(FACTORY_INTERNAL)
    if since(SIERRA_RESTORATION):
        problems.extend(internal.precheck(connection, applied=since(FACTORY_INTERNAL)))
        if since(FACTORY_INTERNAL):
            problems.extend(factory_internal_catalog_problems(connection, history))
    else:
        reject_future(internal, "121")
        if "user_module_permissions" in tables:
            future = connection.execute(sa.text("SELECT EXISTS(SELECT 1 FROM public.user_module_permissions "
                "WHERE permission_key='factory_confirmed_orders')")).scalar_one()
            if future:
                problems.append("Future121 permission exists below its revision; review instead of overwriting it.")

    requester = load_contract(FACTORY_REQUESTER)
    if since(FACTORY_INTERNAL):
        problems.extend(requester.precheck(connection, applied=since(FACTORY_REQUESTER)))
    else:
        reject_future(requester, "122")
    if problems:
        raise RuntimeError("Factory/Sierra schema contract: " + "; ".join(problems))
