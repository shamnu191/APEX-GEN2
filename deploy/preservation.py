"""Transaction-bound existing-data checks for the FOUR new Factory revisions.

Never connects independently and never commits. Locks and commit/rollback belong
to deploy.migrate. Stores hashes, column names and table OIDs, not business rows.
A pre-121 permission snapshot is required only when actually applying 121, not
on routine startup of an already-current database.
"""
from __future__ import annotations
from dataclasses import dataclass
import sqlalchemy as sa
from deploy.factory_contracts import (
    FACTORY_INTERNAL, FACTORY_REQUESTER, SIERRA_RESTORATION,
    FactoryHistory, load_contract, sierra_preservation_expressions,
)

@dataclass(frozen=True)
class Snapshot:
    revision: str
    columns: dict
    table_oids: dict
    signatures: dict


def public_columns(connection):
    inspector = sa.inspect(connection)
    return {
        table: tuple(column["name"] for column in inspector.get_columns(table, schema="public"))
        for table in sorted(inspector.get_table_names(schema="public"))
        if table != "alembic_version"
    }


def table_oids(connection):
    rows = connection.execute(sa.text("""SELECT c.relname, c.oid::bigint
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p')
        AND c.relname <> 'alembic_version'""")).all()
    return dict(rows)


def lock_public_tables(connection):
    """Short bounded lock acquisition; pause ERP writes during a database upgrade."""
    inspector = sa.inspect(connection)
    tables = sorted(inspector.get_table_names(schema="public"))
    quote = connection.dialect.identifier_preparer.quote
    if not tables:
        raise RuntimeError("Existing public tables are required; refusing an empty/reset target.")
    names = ", ".join("public." + quote(name) for name in tables)
    connection.execute(sa.text("LOCK TABLE " + names + " IN SHARE ROW EXCLUSIVE MODE"))


def signatures(connection, columns, *, transformations=None, exclude_new_factory_permission=False):
    if not columns:
        raise RuntimeError("Original table/column snapshot is required for preservation verification.")
    transformations = transformations or {}
    connection.execute(sa.text("SET LOCAL TIME ZONE 'UTC'"))
    # Do not let RLS hide rows from validation. PostgreSQL raises instead of
    # silently hashing a filtered subset when the role cannot bypass a policy.
    connection.execute(sa.text("SET LOCAL row_security = off"))
    quote = connection.dialect.identifier_preparer.quote
    result = {}
    for table, fields in sorted(columns.items()):
        approved = transformations.get(table, {})
        projection = ", ".join(
            (approved[field] + " AS " + quote(field)) if field in approved
            else "original." + quote(field) for field in fields
        )
        condition = (" WHERE original.permission_key <> 'factory_confirmed_orders'"
                     if exclude_new_factory_permission and table == "user_module_permissions" else "")
        statement = f"""SELECT count(*)::text,
          COALESCE(sum(('x'||substr(h,1,16))::bit(64)::bigint::numeric),0)::text,
          COALESCE(sum(('x'||substr(h,17,16))::bit(64)::bigint::numeric),0)::text
          FROM (SELECT md5(row_to_json(r)::text) AS h FROM
          (SELECT {projection} FROM public.{quote(table)} AS original{condition}) AS r) AS hashes"""
        result[table] = tuple(connection.execute(sa.text(statement)).one())
    return result


def capture_before(connection, revision):
    module = load_contract(revision)
    columns = public_columns(connection)
    if revision == FACTORY_INTERNAL:
        if "user_module_permissions" not in columns:
            raise RuntimeError("121 requires the original permissions table snapshot.")
        exists = connection.execute(sa.text("SELECT EXISTS(SELECT 1 FROM public.user_module_permissions "
            "WHERE permission_key='factory_confirmed_orders')")).scalar_one()
        if exists:
            raise RuntimeError("121 future permission already exists. Nothing will be overwritten or silently merged.")
    overlap = set(module.NEW_TABLES) & set(columns)
    if overlap:
        raise RuntimeError("Pending migration's new tables already exist: " + ", ".join(sorted(overlap)))
    transforms = sierra_preservation_expressions(FactoryHistory()) if revision == SIERRA_RESTORATION else None
    return Snapshot(revision, columns, table_oids(connection),
                    signatures(connection, columns, transformations=transforms))


def validate_snapshot_shape(before, actual_columns, actual_oids, new_tables):
    if not isinstance(before, Snapshot) or not before.columns:
        raise RuntimeError("Original pre-migration snapshot is missing; no preservation check can be bypassed.")
    expected = set(before.columns) | set(new_tables)
    if set(actual_columns) != expected:
        missing = sorted(expected - set(actual_columns))
        extra = sorted(set(actual_columns) - expected)
        raise RuntimeError("Migration changed unexpected tables; missing=" + str(missing) + "; extra=" + str(extra))
    for table, fields in before.columns.items():
        if not set(fields) <= set(actual_columns[table]):
            raise RuntimeError("An original column was removed: " + table)
        if actual_oids.get(table) != before.table_oids.get(table):
            raise RuntimeError("An original table was replaced instead of retained: " + table)


def verify_after(connection, before):
    if not isinstance(before, Snapshot):
        raise RuntimeError("Original snapshot is mandatory; refusing partial validation.")
    module = load_contract(before.revision)
    validate_snapshot_shape(before, public_columns(connection), table_oids(connection), module.NEW_TABLES)
    added_permission = before.revision == FACTORY_INTERNAL
    if added_permission:
        problems = module.permission_backfill_problems(connection)
        if problems:
            raise RuntimeError(" ".join(problems))
    actual = signatures(connection, before.columns, exclude_new_factory_permission=added_permission)
    differing = sorted(table for table in before.signatures if actual.get(table) != before.signatures[table])
    if differing:
        raise RuntimeError("Existing rows changed outside the declared migration transformation: " + ", ".join(differing))
    # Each authentic migration already verifies its backfill internally. Repeat
    # its contract in the same transaction before allowing the next revision.
    if before.revision == FACTORY_REQUESTER:
        problems = module.precheck(connection, applied=True, verify_empty=True)
    else:
        problems = module.precheck(connection, applied=True, verify_backfill=True)
    if problems:
        raise RuntimeError("Post-migration contract failed: " + "; ".join(problems))
    print("PRESERVATION CHECK PASSED: " + before.revision +
          " | original rows/IDs retained; only declared additions/transformations accepted.", flush=True)
