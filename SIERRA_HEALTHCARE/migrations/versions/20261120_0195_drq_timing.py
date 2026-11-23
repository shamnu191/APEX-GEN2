"""Explicit requested and Warehouse-confirmed delivery windows, Healthcare only.

Historical NULLs remain unknown. No stock, schedule, request, response, primary
key or approval history is rewritten. Dates belong to the canonical DRQ/offer;
an append-only revision snapshot preserves each proposal's timing history.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261120_0195_drq_timing"
down_revision = "20261118_0192_warehouse_rejection"
branch_labels = None
depends_on = None


REQUEST_COLUMNS = {
    "requested_delivery_mode": sa.String(8),
    "requested_delivery_from": sa.Date(),
    "requested_delivery_to": sa.Date(),
}
OFFER_COLUMNS = {
    **REQUEST_COLUMNS,
    "confirmed_delivery_mode": sa.String(8),
    "confirmed_delivery_from": sa.Date(),
    "confirmed_delivery_to": sa.Date(),
    "delivery_confirmation_choice": sa.String(8),
    "delivery_change_reason": sa.Text(),
    "delivery_confirmed_by_user_id": sa.BigInteger(),
    "delivery_confirmed_at": sa.DateTime(timezone=True),
}
CONFIRMATION_CHECK = (
    "(delivery_confirmation_choice IS NULL AND confirmed_delivery_mode IS NULL "
    "AND delivery_confirmed_by_user_id IS NULL AND delivery_confirmed_at IS NULL AND delivery_change_reason IS NULL) OR "
    "(delivery_confirmation_choice IS NOT NULL AND confirmed_delivery_mode IS NOT NULL "
    "AND delivery_confirmed_by_user_id IS NOT NULL AND delivery_confirmed_at IS NOT NULL AND "
    "((delivery_confirmation_choice = 'CHANGE' AND delivery_change_reason IS NOT NULL AND length(btrim(delivery_change_reason)) > 0) OR "
    "(delivery_confirmation_choice = 'CONFIRM' AND requested_delivery_mode IS NOT NULL "
    "AND requested_delivery_mode = confirmed_delivery_mode AND requested_delivery_from = confirmed_delivery_from "
    "AND requested_delivery_to = confirmed_delivery_to AND delivery_change_reason IS NULL)))"
)


def _window_check(prefix):
    return (f"({prefix}_mode IS NULL AND {prefix}_from IS NULL AND {prefix}_to IS NULL) OR "
        f"({prefix}_mode IS NOT NULL AND {prefix}_mode IN ('SINGLE','RANGE') "
        f"AND {prefix}_from IS NOT NULL AND {prefix}_to IS NOT NULL AND {prefix}_from <= {prefix}_to "
        f"AND ({prefix}_mode <> 'SINGLE' OR {prefix}_from = {prefix}_to))")


def precheck(connection, *, applied=False):
    """Read-only metadata checks used by the existing reviewed migration tool."""
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    required = {"users", "delivery_requests", "delivery_request_offers", "delivery_offer_revisions", "apex_database_identity"}
    missing = required - tables
    if missing:
        return ["Missing existing canonical tables: " + ", ".join(sorted(missing))]
    identity = connection.scalar(sa.text("SELECT workspace FROM public.apex_database_identity WHERE id=1"))
    if identity != "healthcare":
        return ["Delivery timing migration belongs to Sierra Healthcare only."]
    expected = {"delivery_requests": REQUEST_COLUMNS, "delivery_request_offers": OFFER_COLUMNS,
                "delivery_offer_revisions": {"delivery_timing_snapshot": postgresql.JSONB()}}
    problems = []
    for table, columns in expected.items():
        actual = {entry["name"]: entry for entry in inspector.get_columns(table, schema="public")}
        present = set(columns) & set(actual)
        if not applied and present:
            problems.append(table + ": timing columns already exist before this revision; inspect the recorded history.")
        if applied:
            for name, kind in columns.items():
                if name not in actual:
                    problems.append(f"Missing {table}.{name}.")
                elif str(actual[name]["type"].compile(dialect=connection.dialect)) != str(kind.compile(dialect=connection.dialect)):
                    problems.append(f"Unexpected type for {table}.{name}.")
    if applied:
        checks = {"delivery_requests": {"ck_drq_requested_delivery_window"},
                  "delivery_request_offers": {"ck_dro_requested_delivery_window", "ck_dro_confirmed_delivery_window", "ck_dro_delivery_confirmation"}}
        for table, required_checks in checks.items():
            names = {entry["name"] for entry in inspector.get_check_constraints(table, schema="public")}
            if required_checks - names:
                problems.append(table + ": missing timing constraints.")
    return problems


def upgrade():
    op.execute("""
    DO $$ BEGIN
      IF (SELECT workspace FROM public.apex_database_identity WHERE id=1) IS DISTINCT FROM 'healthcare' THEN
        RAISE EXCEPTION '0195 Delivery timing migration belongs to Sierra Healthcare only';
      END IF;
    END $$;
    """)
    for name, kind in REQUEST_COLUMNS.items():
        op.add_column("delivery_requests", sa.Column(name, kind, nullable=True))
    for name, kind in OFFER_COLUMNS.items():
        op.add_column("delivery_request_offers", sa.Column(name, kind, nullable=True))
    op.add_column("delivery_offer_revisions", sa.Column("delivery_timing_snapshot", postgresql.JSONB(), nullable=True))
    op.create_foreign_key("fk_dro_delivery_confirmed_by", "delivery_request_offers", "users",
        ["delivery_confirmed_by_user_id"], ["id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_drq_requested_delivery_window", "delivery_requests", _window_check("requested_delivery"))
    op.create_check_constraint("ck_dro_requested_delivery_window", "delivery_request_offers", _window_check("requested_delivery"))
    op.create_check_constraint("ck_dro_confirmed_delivery_window", "delivery_request_offers", _window_check("confirmed_delivery"))
    op.create_check_constraint("ck_dro_delivery_confirmation", "delivery_request_offers", CONFIRMATION_CHECK)


def downgrade():
    raise RuntimeError("Forward-only: requested/confirmed dates and approval history must be preserved.")
