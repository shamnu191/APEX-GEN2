"""Forward-only compatibility for the two historically shipped 0090 schemas.

Called ONLY by 0091, in its existing PostgreSQL transaction. No ORM imports,
commits, version-table changes, stock posting, or destructive recovery. The
Version B rows remain in legacy_0090b_* tables with their original IDs/data.
"""
from pathlib import Path
import importlib.util

import sqlalchemy as sa


A_COLUMNS = {
    "warehouse_stock_holdings": {"id", "holding_ref", "warehouse_id", "hospital_id", "held_for", "remarks", "status", "created_by", "created_at", "cancelled_by", "cancelled_at", "cancel_reason"},
    "warehouse_stock_holding_lines": {"id", "holding_id", "item_id", "inventory_receipt_id", "original_allocation_id", "original_location_id", "held_qty", "transferred_qty"},
    "warehouse_stock_holding_positions": {"id", "holding_line_id", "inventory_receipt_id", "inventory_allocation_id", "location_id", "allocated_qty"},
    "warehouse_stock_holding_transfers": {"id", "holding_line_id", "transfer_out_id", "transfer_out_line_id", "inventory_allocation_id", "quantity", "created_at"},
}
B_COLUMNS = {
    "warehouse_holdings": {"id", "holding_ref", "warehouse_id", "held_for", "remarks", "status", "cancellation_remarks", "created_by_user_id", "created_at", "updated_at"},
    "warehouse_holding_lines": {"id", "holding_id", "item_id", "inventory_allocation_id", "location_id", "original_qty", "remaining_qty", "transferred_qty", "released_qty", "created_at"},
    "warehouse_holding_transfer_lines": {"id", "holding_line_id", "transfer_out_line_id", "quantity", "created_at"},
}
B_CONSTRAINTS = {
    "warehouse_holdings": {"uq_warehouse_holdings_ref", "ck_whh_held_for", "ck_whh_remarks"},
    "warehouse_holding_lines": {"uq_whhl_holding_source", "ck_whhl_original_positive", "ck_whhl_balances_nonnegative", "ck_whhl_conservation"},
    "warehouse_holding_transfer_lines": {"uq_whht_transfer_line", "ck_whht_qty_positive"},
}
B_FOREIGN_KEYS = {
    "warehouse_holdings": {("warehouse_id", "warehouses", "id"), ("created_by_user_id", "users", "id")},
    "warehouse_holding_lines": {("holding_id", "warehouse_holdings", "id"), ("item_id", "items", "id"), ("inventory_allocation_id", "inventory_receipt_locations", "id"), ("location_id", "locations", "id")},
    "warehouse_holding_transfer_lines": {("holding_line_id", "warehouse_holding_lines", "id"), ("transfer_out_line_id", "transfer_out_lines", "id")},
}


class HoldingCompatibilityError(RuntimeError):
    pass


def blocked(message):
    raise HoldingCompatibilityError("Warehouse Holding 0090 compatibility blocked: " + message + ". No compatibility changes were committed. Do not stamp/reset the database.")


def inspect_variant(conn):
    if conn.dialect.name != "postgresql":
        blocked("PostgreSQL is required")
    schema = conn.scalar(sa.text("SELECT current_schema()"))
    inspector = sa.inspect(conn)
    tables = set(inspector.get_table_names(schema=schema))
    a_found = set(A_COLUMNS) & tables
    b_found = set(B_COLUMNS) & tables
    if a_found and b_found:
        blocked("both active Version A and Version B tables exist; reconcile their contents separately")
    expected = A_COLUMNS if a_found else B_COLUMNS if b_found else {}
    if not expected:
        blocked("neither original 0090 schema is present")
    for table, required in expected.items():
        if table not in tables:
            blocked("missing table " + table)
        columns = {c["name"]: c for c in inspector.get_columns(table, schema=schema)}
        if required - columns.keys():
            blocked("missing columns on " + table + ": " + ", ".join(sorted(required - columns.keys())))
        if inspector.get_pk_constraint(table, schema=schema)["constrained_columns"] != ["id"]:
            blocked("unexpected primary key on " + table)
        if not isinstance(columns["id"]["type"], sa.BigInteger):
            blocked("ID must be BIGINT on " + table)
    if a_found:
        return "A"
    if any("legacy_0090b_" + table in tables for table in B_COLUMNS):
        blocked("a legacy archive already exists alongside active Version B tables")
    if {"warehouse_holding_actions", "warehouse_holding_action_lines"} & tables:
        blocked("0091 action tables already exist with Version B")
    for table in B_COLUMNS:
        constraints = {x["name"] for x in inspector.get_check_constraints(table, schema=schema)}
        constraints |= {x["name"] for x in inspector.get_unique_constraints(table, schema=schema)}
        if B_CONSTRAINTS[table] - constraints:
            blocked("incomplete original Version B constraints on " + table)
        fks = {(tuple(f["constrained_columns"]), f["referred_table"], tuple(f["referred_columns"]))
               for f in inspector.get_foreign_keys(table, schema=schema)
               if f["referred_schema"] in (None, schema)}
        if any(((col,), ref, (refcol,)) not in fks for col, ref, refcol in B_FOREIGN_KEYS[table]):
            blocked("unexpected foreign keys on " + table)
    constraint = conn.scalar(sa.text("""SELECT pg_get_constraintdef(oid) FROM pg_constraint
        WHERE conrelid=to_regclass('transfer_outs') AND conname='ck_transfer_outs_source_type'"""))
    if not constraint or "Warehouse Holding" not in constraint:
        blocked("the Version B Transfer Out source constraint is missing")
    external = conn.execute(sa.text("""SELECT c.conrelid::regclass::text
        FROM pg_constraint c WHERE c.contype='f'
        AND c.confrelid IN (to_regclass('warehouse_holdings'),to_regclass('warehouse_holding_lines'),to_regclass('warehouse_holding_transfer_lines'))
        AND c.conrelid NOT IN (to_regclass('warehouse_holdings'),to_regclass('warehouse_holding_lines'),to_regclass('warehouse_holding_transfer_lines')) LIMIT 1""")).first()
    if external:
        blocked("an additional table references Version B: " + external[0])
    return "B"


def _reject_rows(conn, label, sql):
    ids = [str(row[0]) for row in conn.execute(sa.text(sql + " LIMIT 10"))]
    if ids:
        blocked(label + " (record IDs: " + ", ".join(ids) + ")")


def validate_b_data(conn):
    """Read-only validation, also used by the standalone preflight command."""
    _reject_rows(conn, "invalid holding quantities", """SELECT id FROM warehouse_holding_lines
        WHERE original_qty < 0 OR remaining_qty < 0 OR transferred_qty < 0 OR released_qty < 0
        OR original_qty <> remaining_qty + transferred_qty + released_qty""")
    _reject_rows(conn, "unknown or inconsistent holding status", """SELECT h.id FROM warehouse_holdings h
        LEFT JOIN (SELECT holding_id,sum(original_qty) original,sum(remaining_qty) remaining,
                   sum(transferred_qty) transferred,sum(released_qty) released
                   FROM warehouse_holding_lines GROUP BY holding_id) q ON q.holding_id=h.id
        WHERE coalesce(q.original,0)<=0 OR h.status NOT IN ('ACTIVE','PARTIALLY TRANSFERRED','TRANSFERRED OUT','CANCELLED')
        OR h.status <> CASE WHEN q.remaining=0 AND q.released>0 THEN 'CANCELLED'
                            WHEN q.remaining=0 AND q.transferred=q.original THEN 'TRANSFERRED OUT'
                            WHEN q.transferred>0 THEN 'PARTIALLY TRANSFERRED' ELSE 'ACTIVE' END
        OR (q.released>0 AND h.status<>'CANCELLED')
        OR (h.status='CANCELLED' AND (h.cancellation_remarks IS NULL OR btrim(h.cancellation_remarks)=''))""")
    _reject_rows(conn, "broken item/receipt/location lineage", """SELECT l.id FROM warehouse_holding_lines l
        LEFT JOIN warehouse_holdings h ON h.id=l.holding_id
        LEFT JOIN inventory_receipt_locations a ON a.id=l.inventory_allocation_id
        LEFT JOIN inventory_receipts r ON r.id=a.receipt_id
        LEFT JOIN locations loc ON loc.id=l.location_id
        LEFT JOIN locations current_loc ON current_loc.id=a.location_id
        WHERE h.id IS NULL OR a.id IS NULL OR r.id IS NULL OR loc.id IS NULL
        OR r.item_id<>l.item_id
        OR (l.remaining_qty>0 AND (l.location_id<>a.location_id OR current_loc.warehouse_id IS DISTINCT FROM h.warehouse_id))""")
    _reject_rows(conn, "transfer totals do not match holding lines", """SELECT l.id FROM warehouse_holding_lines l
        LEFT JOIN (SELECT holding_line_id,sum(quantity) qty FROM warehouse_holding_transfer_lines GROUP BY holding_line_id) t
        ON t.holding_line_id=l.id WHERE coalesce(t.qty,0)<>l.transferred_qty""")
    _reject_rows(conn, "broken Transfer Out lineage", """SELECT t.id FROM warehouse_holding_transfer_lines t
        LEFT JOIN warehouse_holding_lines l ON l.id=t.holding_line_id
        LEFT JOIN inventory_receipt_locations a ON a.id=l.inventory_allocation_id
        LEFT JOIN transfer_out_lines p ON p.id=t.transfer_out_line_id
        LEFT JOIN transfer_outs h ON h.id=p.transfer_out_id
        WHERE l.id IS NULL OR p.id IS NULL OR h.id IS NULL OR t.quantity<=0
        OR p.inventory_receipt_location_id<>l.inventory_allocation_id OR p.inventory_receipt_id<>a.receipt_id
        OR p.item_id<>l.item_id OR p.quantity<>t.quantity
        OR h.source_type IS DISTINCT FROM 'Warehouse Holding' OR h.source_record_id IS DISTINCT FROM l.holding_id""")
    # A historical full-position relocation may change a live location label;
    # physical Transfer Out rows retain their own original Location and are untouched.
    return dict(conn.execute(sa.text("""SELECT
        (SELECT count(*) FROM warehouse_holdings) AS holdings,
        (SELECT count(*) FROM warehouse_holding_lines WHERE original_qty>0) AS copied_lines,
        (SELECT count(*) FROM warehouse_holding_lines WHERE original_qty=0) AS archived_zero_lines,
        (SELECT count(*) FROM warehouse_holding_transfer_lines) AS transfers,
        (SELECT coalesce(sum(remaining_qty),0) FROM warehouse_holding_lines) AS remaining_qty,
        (SELECT coalesce(sum(transferred_qty),0) FROM warehouse_holding_lines) AS transferred_qty,
        (SELECT coalesce(sum(released_qty),0) FROM warehouse_holding_lines) AS cancelled_qty""")).mappings().one())


def _create_a_tables():
    # Reuse the immutable original A DDL, under the CURRENT cloud 0092 transaction.
    # This does not invoke Alembic upgrade/stamp or change the revision table.
    # The deployed history retained this DDL under 20261025_0091, not the
    # similarly numbered local-history filename. Applied scripts stay intact.
    path = Path(__file__).parent / "versions" / "20261025_0091_warehouse_stock_holdings.py"
    spec = importlib.util.spec_from_file_location("original_0090_a_schema", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.upgrade()


def ensure_current_holding_schema(conn):
    variant = inspect_variant(conn)
    if variant == "A":
        return None
    # Stop the ERP before upgrading. These locks make validation and copying one
    # stable snapshot and prevent transfers/relocations during the reconciliation.
    conn.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    conn.execute(sa.text("""LOCK TABLE warehouse_holdings, warehouse_holding_lines,
        warehouse_holding_transfer_lines, inventory_receipt_locations, inventory_receipts,
        locations, transfer_outs, transfer_out_lines IN ACCESS EXCLUSIVE MODE"""))
    inspect_variant(conn)
    counts = validate_b_data(conn)
    # Only these two B index names collide with A. All legacy data/constraints
    # remain intact. Renaming tables prevents older code silently updating them.
    inspector = sa.inspect(conn)
    quote = conn.dialect.identifier_preparer.quote
    for table, index in (("warehouse_holdings", "ix_whh_created"), ("warehouse_holding_lines", "ix_whhl_holding")):
        if index not in {i['name'] for i in inspector.get_indexes(table)}:
            blocked("missing original Version B index " + index)
        conn.exec_driver_sql("ALTER INDEX " + quote(index) + " RENAME TO " + quote("legacy_b_" + index))
    for table in B_COLUMNS:
        conn.exec_driver_sql("ALTER TABLE " + quote(table) + " RENAME TO " + quote("legacy_0090b_" + table))
    _create_a_tables()
    conn.execute(sa.text("""INSERT INTO warehouse_stock_holdings
        (id,holding_ref,warehouse_id,held_for,remarks,status,created_by,created_at,cancel_reason)
        SELECT id,holding_ref,warehouse_id,held_for,remarks,status,created_by_user_id,created_at,cancellation_remarks
        FROM legacy_0090b_warehouse_holdings"""))
    conn.execute(sa.text("""INSERT INTO warehouse_stock_holding_lines
        (id,holding_id,item_id,inventory_receipt_id,original_allocation_id,original_location_id,held_qty,transferred_qty)
        SELECT l.id,l.holding_id,l.item_id,a.receipt_id,l.inventory_allocation_id,l.location_id,l.original_qty,l.transferred_qty
        FROM legacy_0090b_warehouse_holding_lines l JOIN inventory_receipt_locations a ON a.id=l.inventory_allocation_id
        WHERE l.original_qty>0"""))
    conn.execute(sa.text("""INSERT INTO warehouse_stock_holding_positions
        (id,holding_line_id,inventory_receipt_id,inventory_allocation_id,location_id,allocated_qty)
        SELECT l.id,l.id,a.receipt_id,l.inventory_allocation_id,l.location_id,l.remaining_qty
        FROM legacy_0090b_warehouse_holding_lines l JOIN inventory_receipt_locations a ON a.id=l.inventory_allocation_id
        WHERE l.original_qty>0"""))
    conn.execute(sa.text("""INSERT INTO warehouse_stock_holding_transfers
        (id,holding_line_id,transfer_out_id,transfer_out_line_id,inventory_allocation_id,quantity,created_at)
        SELECT t.id,t.holding_line_id,p.transfer_out_id,t.transfer_out_line_id,p.inventory_receipt_location_id,t.quantity,t.created_at
        FROM legacy_0090b_warehouse_holding_transfer_lines t JOIN transfer_out_lines p ON p.id=t.transfer_out_line_id"""))
    # Verify identity/counts and reservations per exact inventory allocation, not
    # just a grand total which could conceal swapped or omitted positions.
    for table, count_key in zip(A_COLUMNS, ("holdings", "copied_lines", "copied_lines", "transfers")):
        if conn.scalar(sa.text("SELECT count(*) FROM " + table)) != counts[count_key]:
            blocked("copy count mismatch on " + table)
    _reject_rows(conn, "reservation totals changed by allocation", """SELECT coalesce(b.aid,a.aid)
        FROM (SELECT inventory_allocation_id aid,sum(remaining_qty) qty FROM legacy_0090b_warehouse_holding_lines GROUP BY inventory_allocation_id) b
        FULL JOIN (SELECT inventory_allocation_id aid,sum(allocated_qty) qty FROM warehouse_stock_holding_positions GROUP BY inventory_allocation_id) a
        ON a.aid=b.aid WHERE coalesce(a.qty,0)<>coalesce(b.qty,0)""")
    for table in A_COLUMNS:
        conn.execute(sa.text("SELECT setval(pg_get_serial_sequence(:table,'id'),coalesce(max(id),1),count(*)>0) FROM " + table), {"table": table})
    # A real reconciliation event now, never a fabricated historical action or
    # stock movement. Existing audit events and ReferenceCounter rows are untouched.
    conn.execute(sa.text("""INSERT INTO audit_events (created_at,module,action,summary,entity_type,reference,metadata)
        VALUES (CURRENT_TIMESTAMP,'warehouse_stock_holdings','schema_0090b_reconciled',
        'Version B 0090 holdings reconciled to current storage; original records retained in legacy_0090b tables. No physical stock posted.',
        'warehouse_holding_schema','20261022_0091',jsonb_build_object(
        'source_variant','B','holdings',CAST(:holdings AS BIGINT),'copied_lines',CAST(:copied_lines AS BIGINT),
        'archived_zero_lines',CAST(:archived_zero_lines AS BIGINT),'transfers',CAST(:transfers AS BIGINT),
        'remaining_qty',CAST(:remaining_qty AS BIGINT),'transferred_qty',CAST(:transferred_qty AS BIGINT),
        'cancelled_qty',CAST(:cancelled_qty AS BIGINT)))"""), counts)
    return counts
