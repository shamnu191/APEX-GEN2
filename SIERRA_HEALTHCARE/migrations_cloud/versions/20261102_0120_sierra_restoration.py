"""Supplier-name local routing and above-ordered confirmation restoration.

Preserves canonical rows, quantities, responses, timestamps and shipment history.
Only the explicitly declared routing/issued-status projection is reconciled.
"""
from __future__ import annotations

import re
from alembic import op
import sqlalchemy as sa

revision = "20261102_0120_sierra"
down_revision = "20261101_0119_factory"
branch_labels = None
depends_on = None

ADDITIONS = {}
NEW_TABLES = frozenset()
APPROVED_CHANGED_COLUMNS = {
    "purchase_order_lines": ("procurement_route",),
    "purchase_orders": ("issued_version",),
    "purchase_order_amendments": ("status",),
}
WAITING_CHECK = ("ordered_qty >= 0 AND waiting_qty >= 0 AND shortfall_qty >= 0 "
                 "AND waiting_qty + shortfall_qty = GREATEST(ordered_qty - current_qty, 0)")
PREVIOUS_WAITING_CHECK = ("ordered_qty >= current_qty AND waiting_qty >= 0 AND shortfall_qty >= 0 "
                          "AND waiting_qty + shortfall_qty = ordered_qty - current_qty")

# Existing canonical workflow evidence, never an email draft or a supplier name
# alone. No placement timestamp, sender, delivery outcome or acting user is made up.
PLACED_EVIDENCE_SQL = """(
    po.issued_version > 0 OR po.email_status = 'SENT'
    OR po.status IN ('OPEN','WAITING_SUPPLIER_REVIEW','SUPPLIER_CONFIRMED',
        'SUPPLIER_PARTIALLY_CONFIRMED','SUPPLIER_NOT_CONFIRMED','SUPPLIER_SHORTFALL',
        'PARTIALLY_DISPATCHED','FULLY_DISPATCHED','IN_TRANSIT','PARTIALLY_ARRIVED',
        'ARRIVED_AT_PORT','CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE')
    OR EXISTS (SELECT 1 FROM supplier_responses response
        JOIN supplier_response_lines answer ON answer.supplier_response_id=response.id
        WHERE response.purchase_order_id=po.id AND answer.response_recorded IS TRUE)
    OR EXISTS (SELECT 1 FROM purchase_order_dispatches dispatch WHERE dispatch.purchase_order_id=po.id)
    OR EXISTS (SELECT 1 FROM purchase_order_dispatch_lines dispatch_line
        JOIN purchase_order_lines line ON line.id=dispatch_line.purchase_order_line_id
        WHERE line.purchase_order_id=po.id)
)"""

FUNCTION_BODIES = {
    "apex_0120_route_po_line": """
DECLARE supplier_name text;
BEGIN
    SELECT supplier.name INTO supplier_name
      FROM purchase_orders po JOIN suppliers supplier ON supplier.id=po.supplier_id
      WHERE po.id=NEW.purchase_order_id FOR SHARE OF supplier;
    NEW.procurement_route := CASE WHEN supplier_name ILIKE '%sierra%'
        THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END;
    RETURN NEW;
END;
""",
    "apex_0120_route_supplier_orders": """
BEGIN
    IF NEW.name IS DISTINCT FROM OLD.name THEN
        UPDATE purchase_order_lines line SET procurement_route=
            CASE WHEN NEW.name ILIKE '%sierra%' THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END
        FROM purchase_orders po WHERE line.purchase_order_id=po.id AND po.supplier_id=NEW.id
          AND line.procurement_route IS DISTINCT FROM
            CASE WHEN NEW.name ILIKE '%sierra%' THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END;
    END IF;
    RETURN NEW;
END;
""",
    "apex_0120_route_po_supplier": """
BEGIN
    IF NEW.supplier_id IS DISTINCT FROM OLD.supplier_id THEN
        UPDATE purchase_order_lines line SET procurement_route=
            CASE WHEN supplier.name ILIKE '%sierra%' THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END
        FROM suppliers supplier WHERE line.purchase_order_id=NEW.id AND supplier.id=NEW.supplier_id;
    END IF;
    RETURN NEW;
END;
""",
}
TRIGGERS = {
    "trg_0120_po_line_route": ("purchase_order_lines", "BEFORE INSERT OR UPDATE OF purchase_order_id, procurement_route", "apex_0120_route_po_line"),
    "trg_0120_supplier_route": ("suppliers", "AFTER UPDATE OF name", "apex_0120_route_supplier_orders"),
    "trg_0120_po_supplier_route": ("purchase_orders", "AFTER UPDATE OF supplier_id", "apex_0120_route_po_supplier"),
}


def _normalize(value):
    value=re.sub(r"::(?:bigint|integer|numeric|text)","",str(value).lower())
    return re.sub(r"[\s()]","",value)


def precheck(connection, *, applied=False, verify_backfill=False):
    if connection.dialect.name != "postgresql":
        return ["0120 requires centralized PostgreSQL."]
    inspector=sa.inspect(connection)
    required={"suppliers","purchase_orders","purchase_order_lines","purchase_order_amendments",
        "supplier_responses","supplier_response_lines","supplier_confirmation_event_lines",
        "purchase_order_dispatches","purchase_order_dispatch_lines"}
    missing=required-set(inspector.get_table_names(schema="public"))
    if missing:return ["0120 canonical prerequisite tables missing: "+", ".join(sorted(missing))]
    problems=[]
    for table in sorted(required):
        columns={c["name"]:c for c in inspector.get_columns(table,schema="public")}
        if not isinstance(columns.get("id",{}).get("type"),sa.BigInteger):
            problems.append("0120 canonical BIGINT identity missing: "+table)
    actual={c["name"]:c["sqltext"] for c in inspector.get_check_constraints("supplier_confirmation_event_lines",schema="public")}
    expected=WAITING_CHECK if applied else PREVIOUS_WAITING_CHECK
    if _normalize(actual.get("ck_supplier_confirmation_waiting","")) != _normalize(expected):
        problems.append("0120 supplier confirmation waiting/shortfall constraint differs from the reviewed contract.")
    if applied:
        for name,body in FUNCTION_BODIES.items():
            stored=connection.execute(sa.text("SELECT p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname=:name AND p.pronargs=0"),{"name":name}).scalar_one_or_none()
            if stored is None or re.sub(r"\s+","",stored)!=re.sub(r"\s+","",body):
                problems.append("0120 automatic Supplier routing function missing/changed: "+name)
        for name,(table,events,function) in TRIGGERS.items():
            row=connection.execute(sa.text("""SELECT t.tgenabled,pg_get_triggerdef(t.oid) AS definition
                FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='public' AND c.relname=:table AND t.tgname=:name AND NOT t.tgisinternal"""),{"table":table,"name":name}).first()
            if row is None or row[0] != 'O' or events.lower() not in row[1].lower() or function not in row[1]:
                problems.append("0120 automatic Supplier routing trigger missing/changed: "+name)
        inconsistent=connection.execute(sa.text("""SELECT EXISTS(SELECT 1 FROM purchase_order_lines line
            JOIN purchase_orders po ON po.id=line.purchase_order_id JOIN suppliers supplier ON supplier.id=po.supplier_id
            WHERE line.procurement_route <> CASE WHEN supplier.name ILIKE '%sierra%' THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END)""")).scalar_one()
        if inconsistent:problems.append("0120 PO-line route disagrees with the canonical Supplier name.")
        if verify_backfill:
            pending=connection.execute(sa.text("SELECT EXISTS(SELECT 1 FROM purchase_orders po WHERE "+PLACED_EVIDENCE_SQL+" AND po.issued_version<>po.document_version)")).scalar_one()
            if pending:problems.append("0120 existing placed PO lines were not made available.")
            pending_amendments=connection.execute(sa.text("""SELECT EXISTS(SELECT 1 FROM purchase_order_amendments amendment
                JOIN purchase_orders po ON po.id=amendment.purchase_order_id
                WHERE amendment.status='PREPARED' AND po.issued_version>=amendment.document_version)""")).scalar_one()
            if pending_amendments:problems.append("0120 existing placed amendment activation is incomplete.")
    else:
        for name in FUNCTION_BODIES:
            if connection.execute(sa.text("SELECT EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname=:name)"),{"name":name}).scalar_one():
                problems.append("Future0120 routing function already exists: "+name)
    return problems


def upgrade():
    connection=op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    connection.execute(sa.text("SET LOCAL statement_timeout='300s'"))
    connection.execute(sa.text("SELECT pg_advisory_xact_lock(7041102,120)"))
    problems=precheck(connection)
    if problems:raise RuntimeError("0120 migration stopped: "+" ".join(problems))
    connection.execute(sa.text("""LOCK TABLE suppliers,purchase_orders,purchase_order_lines,
        supplier_responses,supplier_response_lines,purchase_order_amendments,
        purchase_order_dispatches,purchase_order_dispatch_lines IN SHARE ROW EXCLUSIVE MODE"""))
    op.drop_constraint("ck_supplier_confirmation_waiting","supplier_confirmation_event_lines",type_="check")
    op.create_check_constraint("ck_supplier_confirmation_waiting","supplier_confirmation_event_lines",WAITING_CHECK)
    connection.execute(sa.text("""UPDATE purchase_order_lines line SET procurement_route=
        CASE WHEN supplier.name ILIKE '%sierra%' THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END
        FROM purchase_orders po JOIN suppliers supplier ON supplier.id=po.supplier_id
        WHERE line.purchase_order_id=po.id AND line.procurement_route IS DISTINCT FROM
          CASE WHEN supplier.name ILIKE '%sierra%' THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END"""))
    connection.execute(sa.text("UPDATE purchase_orders po SET issued_version=document_version WHERE "+PLACED_EVIDENCE_SQL+" AND issued_version<document_version"))
    connection.execute(sa.text("""UPDATE purchase_order_amendments amendment SET status='ISSUED'
        FROM purchase_orders po WHERE po.id=amendment.purchase_order_id
        AND amendment.status='PREPARED' AND amendment.document_version<=po.issued_version"""))
    for name,body in FUNCTION_BODIES.items():
        op.execute(sa.text("CREATE FUNCTION "+name+"() RETURNS trigger LANGUAGE plpgsql AS $body$"+body+"$body$"))
    for name,(table,events,function) in TRIGGERS.items():
        op.execute(sa.text("CREATE TRIGGER "+name+" "+events+" ON "+table+" FOR EACH ROW EXECUTE FUNCTION "+function+"()"))
    problems=precheck(connection,applied=True,verify_backfill=True)
    if problems:raise RuntimeError("0120 migration verification failed: "+" ".join(problems))


def downgrade():
    raise RuntimeError("0120 must not reintroduce a confirmation cap or hide restored Factory orders. Restore a verified backup with its matching source for a deliberate rollback; no historical business record was deleted.")
