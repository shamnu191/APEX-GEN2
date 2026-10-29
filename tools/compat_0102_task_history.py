"""Retain valid 0102 Delivery Request task links during the guided upgrade.

Why this exists: the frozen 0103 precheck rejects ANY workflow_task_links row,
although its DDL never changes that table or its Task/Delivery Request targets.
The reviewed policy below accepts only intact delivery-subject links. It is not
an empty precheck, a data conversion, a stamp or an alternative migration.

The historical revision files remain byte-for-byte unchanged. The online
Alembic environment may scope this replacement *validation* to one connection
only when the backup/rehearsal runner explicitly supplies its config flag.
All original migration operations execute, and the runner compares every
pre-existing column/value before commit. No business writes occur in this file.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
from pathlib import Path
from typing import Callable

import sqlalchemy as sa

BASE = "20261029_0103_workflow"
COMPAT = "20261029_0104_compat"
CONFIG_FLAG = "apex_retain_reviewed_0102_delivery_task_links"
SOURCE_HASH = "6df26e2ebd40689ed11a3f40b85279aaf9b82b793617e665b283a68365e044f5"
LEGACY_LINK_BLOCKER = (
    "workflow_task_links contains legacy business history; a reviewed conversion is required."
)
WORKFLOW_COLUMNS = {
    "id": ("BIGINT", False), "task_id": ("BIGINT", False),
    "sales_order_request_id": ("BIGINT", True),
    "delivery_request_id": ("BIGINT", True),
    "delivery_offer_id": ("BIGINT", True), "stage": ("VARCHAR(40)", False),
}
LINK_FKS = {
    "task_id": "tasks", "sales_order_request_id": "sales_order_requests",
    "delivery_request_id": "delivery_requests", "delivery_offer_id": "delivery_request_offers",
}
RELATED_COLUMNS = {
    "tasks": {"id"}, "sales_order_requests": {"id"},
    "delivery_requests": {"id"},
    "delivery_request_offers": {"id", "delivery_request_id", "is_current", "revision_number", "supersedes_offer_id"},
    "delivery_request_lines": {"id", "delivery_request_id"},
    "delivery_request_offer_lines": {"id", "offer_id", "delivery_request_line_id"},
}

LINK_INTEGRITY_SQL = """
SELECT count(*) AS total_links,
 count(*) FILTER (WHERE t.id IS NULL) AS missing_task,
 count(*) FILTER (WHERE w.delivery_request_id IS NULL OR d.id IS NULL) AS missing_delivery_request,
 count(*) FILTER (WHERE w.sales_order_request_id IS NOT NULL) AS unsupported_sales_link,
 count(*) FILTER (WHERE w.delivery_offer_id IS NOT NULL AND o.id IS NULL) AS missing_offer,
 count(*) FILTER (WHERE w.delivery_offer_id IS NOT NULL AND o.id IS NOT NULL
     AND o.delivery_request_id IS DISTINCT FROM w.delivery_request_id) AS offer_request_mismatch,
 count(*) FILTER (WHERE w.stage IS NULL OR w.stage NOT IN ('REQUESTER_REVIEW','WAREHOUSE_REVISION')) AS unsupported_stage
FROM public.workflow_task_links w
LEFT JOIN public.tasks t ON t.id=w.task_id
LEFT JOIN public.delivery_requests d ON d.id=w.delivery_request_id
LEFT JOIN public.delivery_request_offers o ON o.id=w.delivery_offer_id
"""
OFFER_HISTORY_SQL = """
SELECT count(*) FILTER (WHERE is_current IS DISTINCT FROM TRUE
 OR revision_number IS DISTINCT FROM 1 OR supersedes_offer_id IS NOT NULL) AS historical_offers,
 (SELECT count(*) FROM (SELECT delivery_request_id FROM public.delivery_request_offers
   GROUP BY delivery_request_id HAVING count(*)>1) q) AS multiple_offer_requests
FROM public.delivery_request_offers
"""
OFFER_LINKS_SQL = """
SELECT count(*) AS total_offer_lines,
 count(*) FILTER (WHERE o.id IS NULL OR r.id IS NULL
 OR o.delivery_request_id IS DISTINCT FROM r.delivery_request_id) AS invalid_offer_line_links
FROM public.delivery_request_offer_lines l
LEFT JOIN public.delivery_request_offers o ON o.id=l.offer_id
LEFT JOIN public.delivery_request_lines r ON r.id=l.delivery_request_line_id
"""
DUPLICATE_TASK_SQL = """
SELECT count(*) FROM (SELECT task_id FROM public.workflow_task_links
 GROUP BY task_id HAVING count(*)>1) q
"""


def verify_revision(module) -> None:
    """A changed historical migration cannot inherit this policy implicitly."""
    path = Path(module.__file__).resolve()
    if (getattr(module, "revision", None) != COMPAT
            or getattr(module, "down_revision", None) != BASE
            or path.name != "20261029_0104_compat_compat.py"
            or hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != SOURCE_HASH):
        raise ValueError("0102 task-history review requires the unchanged authentic 0103 migration.")


def _schema_errors(connection) -> list[str]:
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    required = {"workflow_task_links": set(WORKFLOW_COLUMNS), **RELATED_COLUMNS}
    errors = []
    if connection.execute(sa.text("SELECT current_schema()")).scalar_one() != "public":
        return ["0102 history review requires the canonical public schema."]
    for table, names in required.items():
        if table not in tables:
            errors.append("0102 history review missing table: " + table)
            continue
        columns = {c["name"]: c for c in inspector.get_columns(table, schema="public")}
        if names - set(columns):
            errors.append("0102 history review missing columns: " + table)
        for name in names & set(columns):
            if (name == "id" or name.endswith("_id")) and str(columns[name]["type"]) != "BIGINT":
                errors.append("Non-BIGINT history relationship: " + table + "." + name)
        if table == "workflow_task_links":
            if set(columns) != set(WORKFLOW_COLUMNS):
                errors.append("workflow_task_links is not the reviewed six-column 0102 schema.")
            for field, (kind, nullable) in WORKFLOW_COLUMNS.items():
                col = columns.get(field)
                if col is None or str(col["type"]) != kind or bool(col["nullable"]) != nullable:
                    errors.append("Unreviewed workflow_task_links column: " + field)
            if inspector.get_pk_constraint(table, schema="public").get("constrained_columns") != ["id"]:
                errors.append("workflow_task_links canonical primary key is missing.")
            if not columns.get("id", {}).get("identity"):
                errors.append("workflow_task_links BIGINT identity generator is missing.")
            checks = inspector.get_check_constraints(table, schema="public")
            if not any(c.get("name") == "ck_workflow_task_subject" for c in checks):
                errors.append("workflow_task_links canonical subject constraint is missing.")
            unique = inspector.get_unique_constraints(table, schema="public")
            if not any(u.get("column_names") == ["task_id"] for u in unique):
                errors.append("workflow_task_links task uniqueness is missing.")
            fks = inspector.get_foreign_keys(table, schema="public")
            for column, target in LINK_FKS.items():
                if not any(f.get("constrained_columns") == [column]
                           and f.get("referred_schema") in (None, "public")
                           and f.get("referred_table") == target and f.get("referred_columns") == ["id"]
                           for f in fks):
                    errors.append("workflow_task_links canonical FK is missing: " + column)
    if errors:
        return errors
    # Avoid accepting apparently clean data hidden by row-level security.
    protected = list(required)
    rls = connection.execute(sa.text("""
        SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname=ANY(:tables) AND c.relrowsecurity
    """), {"tables": protected}).scalars()
    errors.extend("History table has unreviewed row-level security: " + str(name) for name in rls)
    unvalidated = connection.execute(sa.text("""
        SELECT t.relname, c.conname FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
        JOIN pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='public'
        AND t.relname=ANY(:tables) AND NOT c.convalidated
    """), {"tables": protected}).all()
    errors.extend("Unvalidated history constraint: " + str(t) + "." + str(c) for t, c in unvalidated)
    return errors


def retained_history_errors(connection) -> list[str]:
    """Read live relationships, including checks the old early return concealed."""
    errors = _schema_errors(connection)
    if errors:
        return errors
    for sql, totals in ((LINK_INTEGRITY_SQL, {"total_links"}),
                        (OFFER_HISTORY_SQL, set()),
                        (OFFER_LINKS_SQL, {"total_offer_lines"})):
        row = dict(connection.execute(sa.text(sql)).mappings().one())
        errors.extend("0102 retained-history check failed: " + key + "=" + str(value)
                      for key, value in row.items() if key not in totals and int(value or 0) != 0)
    duplicates = connection.execute(sa.text(DUPLICATE_TASK_SQL)).scalar_one()
    if duplicates:
        errors.append("0102 retained-history check failed: duplicate task links=" + str(duplicates))
    return errors


def precheck(connection, module, original: Callable | None = None) -> list[str]:
    """Extend just the blanket link blocker; retain every other original refusal."""
    verify_revision(module)
    checker = original or module.precheck
    problems = list(checker(connection))
    if LEGACY_LINK_BLOCKER not in problems:
        return problems
    # Never make other failed schema/data checks disappear. SQL below requires
    # an authentic schema; if another blocker exists, preserve all errors.
    others = [error for error in problems if error != LEGACY_LINK_BLOCKER]
    if others:
        return problems
    history_errors = retained_history_errors(connection)
    if history_errors:
        return [LEGACY_LINK_BLOCKER, *history_errors]
    return []


def _table_oid(connection) -> int:
    value = connection.execute(sa.text("""
        SELECT c.oid::bigint FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='workflow_task_links' AND c.relkind='r'
    """)).scalar_one_or_none()
    if value is None:
        raise ValueError("The retained workflow_task_links table identity is unavailable.")
    return int(value)


@contextmanager
def scoped_guided_review(history, connection, *, enabled=False):
    """Use the reviewed validator only in an explicitly authorized guided run.

    The immutable upgrade() rechecks this validator under its original locks.
    Restore the in-memory callable even after a failed DDL operation. No SQL
    result is faked, no rows are temporarily removed, and no version is stamped.
    """
    if not enabled:
        yield
        return
    versions = list(connection.execute(sa.text(
        "SELECT version_num FROM public.alembic_version ORDER BY version_num")).scalars())
    if versions != [BASE]:
        yield
        return
    module = history.get_revision(COMPAT).module
    verify_revision(module)
    original = module.precheck
    if getattr(original, "_apex_retained_history", False):
        raise ValueError("Nested 0102 history review is not permitted.")
    errors = precheck(connection, module, original)
    if errors:
        raise ValueError("0102 history retention refused: " + " ".join(errors))
    # No special adaptation is needed for an empty workflow table.
    populated = connection.execute(sa.text(
        'SELECT EXISTS (SELECT 1 FROM "workflow_task_links" LIMIT 1)')).scalar_one()
    if not populated:
        yield
        return
    original_oid = _table_oid(connection)

    def checked_same_connection(bound_connection):
        if bound_connection is not connection:
            return ["0102 history validation cannot be reused on a different connection."]
        return precheck(bound_connection, module, original)

    checked_same_connection._apex_retained_history = True
    module.precheck = checked_same_connection
    print("[HISTORY] Validated Delivery Request task links will be retained unchanged.", flush=True)
    try:
        yield
        if _table_oid(connection) != original_oid:
            raise ValueError("workflow_task_links identity changed; migration must roll back.")
        errors = retained_history_errors(connection)
        if errors:
            raise ValueError("Retained-history postcheck failed: " + " ".join(errors))
    finally:
        module.precheck = original
