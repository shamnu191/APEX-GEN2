"""Healthcare-only origin and target metadata for canonical Stock Holdings."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261123_0215_ops_holding"
down_revision = "20261123_0213_po_status"
branch_labels = None
depends_on = None


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    if not {"apex_database_identity", "warehouse_stock_holdings"}.issubset(tables):
        return ["Healthcare database identity and canonical Holding tables are required."]
    row = connection.execute(sa.text("SELECT workspace, instance_id FROM public.apex_database_identity WHERE id=1")).one_or_none()
    if not row or row.workspace != "healthcare" or row.instance_id is None or "alembic_version_life" in tables:
        return ["Operations Stock Holding migration must target the identified Sierra Healthcare database."]
    if connection.scalar(sa.text("SELECT to_regprocedure('public.apex_operational_reset_fence_0197()')")) is None:
        return ["The existing Healthcare operational maintenance guard is required."]
    present = "operations_stock_holding_origins" in tables
    if present != applied:
        return ["Unexpected Operations Holding metadata state. Review the applied revisions."]
    if applied:
        cols = {c["name"]: c for c in inspector.get_columns("operations_stock_holding_origins", schema="public")}
        if set(cols) != {"holding_id", "required_items"} or any(c["nullable"] for c in cols.values()):
            return ["Operations Holding origin metadata is incomplete."]
        if not isinstance(cols['holding_id']['type'], sa.BigInteger) or not isinstance(cols['required_items']['type'], postgresql.JSONB):
            return ["Operations Holding metadata types do not match."]
        if inspector.get_pk_constraint("operations_stock_holding_origins",schema="public")["constrained_columns"] != ["holding_id"]:
            return ["Operations Holding origin must have one row per canonical Holding."]
        fks = inspector.get_foreign_keys("operations_stock_holding_origins", schema="public")
        if not any(fk["constrained_columns"] == ["holding_id"] and fk["referred_table"] == "warehouse_stock_holdings"
                   and fk["referred_columns"] == ["id"] and fk.get("options", {}).get("ondelete") == "RESTRICT" for fk in fks):
            return ["Operations Holding origin requires its protected canonical Holding reference."]
        guarded = connection.scalar(sa.text("""SELECT EXISTS(SELECT 1 FROM pg_trigger t
            JOIN pg_proc p ON p.oid=t.tgfoid
            WHERE t.tgrelid='public.operations_stock_holding_origins'::regclass
              AND NOT t.tgisinternal AND t.tgname='trg_reset_fence_0197'
              AND t.tgenabled='O' AND t.tgtype=31 AND p.proname='apex_operational_reset_fence_0197')"""))
        if not guarded:
            return ["Operations Holding metadata maintenance guard is missing or disabled."]
    return []


def upgrade():
    bind = op.get_bind()
    if errors := precheck(bind):
        raise RuntimeError("0215 precheck failed: " + " ".join(errors))
    op.create_table("operations_stock_holding_origins",
        sa.Column("holding_id", sa.BigInteger(), sa.ForeignKey("public.warehouse_stock_holdings.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("required_items", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint("jsonb_typeof(required_items) = 'object' AND required_items <> '{}'::jsonb", name="ck_osh_required_items"),
        schema="public")
    op.execute("""CREATE TRIGGER trg_reset_fence_0197 BEFORE INSERT OR UPDATE OR DELETE
        ON public.operations_stock_holding_origins FOR EACH ROW
        EXECUTE FUNCTION public.apex_operational_reset_fence_0197()""")
    if errors := precheck(bind, applied=True):
        raise RuntimeError("0215 verification failed: " + " ".join(errors))


def downgrade():
    raise RuntimeError("0215 is forward-only. Preserve confirmed Holding origins and targets.")
