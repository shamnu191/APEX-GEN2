"""Healthcare 0200 complete business reset ownership & source fencing.

Forward-only schema/trigger changes only. No reset, delete, cleanup, data
alteration, sequence restart or database stamp occurs from this migration.
The existing 0199 authenticated Healthcare reset service remains the sole
explicit executor; the 0200 UI exposes one comprehensive business scope.
"""
from pathlib import Path
from alembic import op
import sqlalchemy as sa

revision = "20261121_0200_business_reset"
down_revision = "20261121_0199_received_reset"
branch_labels = None
depends_on = None

REQUIRED = {"apex_database_identity", "inventory_reset_runs", "inventory_reset_retired_sources",
            "purchase_orders", "shipments", "warehouse_receipts", "operations_orders", "invoices", "tasks"}

def _sql():
    return (Path(__file__).resolve().parents[1] / "schema" / "inventory_reset_0200_business_guards.sql").read_text(encoding="utf-8")

def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    if missing := REQUIRED - tables:
        return ["Missing required Healthcare source tables: " + ", ".join(sorted(missing))]
    identity = connection.execute(sa.text(
        "SELECT workspace, instance_id FROM public.apex_database_identity WHERE id=1")).one_or_none()
    if not identity or identity.workspace != "healthcare" or identity.instance_id is None:
        return ["Business reset migration is restricted to an identified Sierra Healthcare database."]
    if connection.scalar(sa.text("SELECT to_regclass('public.alembic_version_life')")) is not None:
        return ["Sierra Life migration markers cannot be installed in the Healthcare target."]
    found = set(connection.scalars(sa.text("""SELECT c.relname FROM pg_trigger t
       JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
       WHERE NOT t.tgisinternal AND n.nspname='public' AND t.tgname='trg_reset_fence_0197'
       AND t.tgenabled='O' """)))
    required_base = {"warehouse_receipts", "shipments"}
    if not required_base.issubset(found):
        return ["Existing 0199 reset fence is incomplete; apply the earlier migrations first."]
    admin = "admin_action_reversals" in tables
    if admin:
        columns = {c["name"] for c in inspector.get_columns("admin_action_reversals", schema="public")}
        if ("retired_business_target" in columns) != bool(applied):
            return ["Admin reversal archive schema disagrees with its recorded migration revision."]
    if applied:
        # Only tables on which 0200 actually creates a reset fence must have
        # that trigger.  The final DO block checks `admin_action_reversals`
        # using to_regclass solely to add its archived-reference column; it
        # MUST NOT have a business-transaction reset fence, since it is
        # protected Admin audit data.  Matching every to_regclass call used to
        # require a fictitious trigger there and rolled the migration back.
        import re
        names = set(re.findall(
            r'CREATE TRIGGER trg_reset_fence_0197\s+BEFORE INSERT OR UPDATE OR DELETE\s+'
            r'ON public\."([a-z0-9_]+)"', _sql()
        ))
        if len(names) != 117:
            return ["The reviewed 0200 Healthcare transaction-fence inventory is incomplete."]
        if missing := (names & tables) - found:
            return ["Missing/disabled Healthcare transaction fences: " + ", ".join(sorted(missing))]
    return []

def upgrade():
    connection = op.get_bind()
    if problems := precheck(connection, applied=False):
        raise RuntimeError("0200 Healthcare business reset precheck failed: " + " ".join(problems))
    # psycopg3 disallows executing many DDL statements as one prepared query.
    # Each individual DO block is an atomic statement in Alembic's migration
    # transaction; all blocks roll back together if a single block fails.
    import re
    sql = _sql()
    blocks = re.findall(r"DO \$migration0200\$.*?END \$migration0200\$;|DO \$admin0200\$.*?END \$admin0200\$;", sql, re.S)
    if len(blocks) != 118:
        raise RuntimeError("The reviewed business reset migration SQL is incomplete; no DDL was applied.")
    for block in blocks:
        op.execute(block)
    if problems := precheck(connection, applied=True):
        raise RuntimeError("0200 Healthcare business reset verification failed: " + " ".join(problems))

def downgrade():
    raise RuntimeError("0200 is forward-only. Permanent retirement and reset audit must not be weakened.")
