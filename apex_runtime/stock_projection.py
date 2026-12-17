"""Verified position balances, local to each workspace database.

A source mutation invalidates the exact positions in its transaction. A reader
sees either verified rows or the authoritative ledger for those positions in
the *same statement snapshot*. No GET starts a repair, touches the ledger, or
waits on the verifier. Confirmation and owner-specific checks stay on the ORM
ledger. Reservation/offer expiry uses the transaction clock, with the local
business day checked separately at read time.
"""
from datetime import date
from importlib import import_module
import logging
import os
import threading
import time

from flask import has_request_context, request
from sqlalchemy import (
    BigInteger, DateTime, Numeric, and_, case, cast, column, func, null, or_,
    select, table, text, true, union_all,
)

log = logging.getLogger(__name__)


def _enabled():
    return os.getenv("APEX_STOCK_PROJECTION", "1").strip().lower() not in {"0", "false", "off", "no"}


def read_enabled():
    return _enabled() and has_request_context() and request.method in {"GET", "HEAD"}


def _fields(life):
    return (
        "allocation_id", "receipt_id", "location_id", "received_location_qty",
        "transferred_out_qty", "returned_qty", *(("removed_qty",) if life else ()),
        "remaining_qty", "raw_remaining_qty", "booking_allocated_qty", "on_hold_qty",
        "warehouse_held_qty", "held_stock_qty", *(() if life else ("direct_allocated_qty",)),
        "allocated_qty", "available_qty",
    )


def _source(life):
    workspace = "LIFE" if life else "HEALTHCARE"
    return import_module(f"SIERRA_{workspace}.app.modules.inventory.balances")


def projected_balance(name, *, life, receipt_ids, item_ids, allocation_ids,
                      include_reservations, current_only=False):
    source = _source(life)
    receipt, position = source.InventoryReceipt, source.InventoryReceiptLocation
    fields = _fields(life)

    def columns():
        for key in fields:
            integer = key.endswith("_id") or (not life and key == "received_location_qty")
            field_type = BigInteger if integer else Numeric
            if life and key in {"received_location_qty", "removed_qty", "raw_remaining_qty"}:
                # Preserve integral pieces and exact fractional raw measures.
                field_type = position.quantity.type
            yield column(key, field_type)

    balance = table("stock_position_balances", *columns(),
                    column("verified_at", DateTime(timezone=True)),
                    column("valid_until", DateTime(timezone=True)))
    checked = and_(balance.c.verified_at.is_not(None),
                   or_(balance.c.valid_until.is_(None), balance.c.valid_until > func.current_timestamp()))

    # Start from source positions for the cold path. A missing derived row is
    # never a zero, even during backfill or recovery from a deleted projection.
    ready = select(*(balance.c[k] for k in fields)).where(checked)
    missing = (select(position.id.label("allocation_id")).select_from(position)
               .outerjoin(balance, balance.c.allocation_id == position.id).where(~checked))
    if receipt_ids is not None:
        ready = ready.where(balance.c.receipt_id.in_(receipt_ids))
        missing = missing.where(position.receipt_id.in_(receipt_ids))
    if item_ids is not None:
        receipts = select(receipt.id).where(receipt.item_id.in_(item_ids))
        ready = ready.where(balance.c.receipt_id.in_(receipts))
        missing = missing.where(position.receipt_id.in_(receipts))
    if allocation_ids is not None:
        ready = ready.where(balance.c.allocation_id.in_(allocation_ids))
        missing = missing.where(position.id.in_(allocation_ids))
    # Bound arrays even for sparse BIGINT identities. No ledger execution when
    # every requested position is verified and within its reservation deadline.
    numbered = missing.add_columns(func.row_number().over().label("seq")).subquery()
    batches = (select(func.array_agg(numbered.c.allocation_id).label("ids"))
               .group_by((numbered.c.seq - 1).self_group().op("/")(1024))).subquery()
    live = func.apx_ledger_0327(batches.c.ids).table_valued(*columns()).lateral()
    fallback = select(*live.c).select_from(batches.join(live, true()))
    rows = union_all(ready, fallback).subquery()
    cols = dict(rows.c.items())
    if not include_reservations:
        for key in fields[fields.index("booking_allocated_qty"):]:
            cols[key] = cast(null(), BigInteger).label(key)
    elif not life:
        cols["available_qty"] = case((receipt.exp_date < source.business_today(), 0),
                                     else_=rows.c.available_qty).label("available_qty")
    stmt = select(*cols.values()).select_from(rows)
    if not life and (include_reservations or current_only):
        stmt = stmt.join(receipt, receipt.id == rows.c.receipt_id)
        if current_only:
            stmt = stmt.where(source.nonexpired_stock_predicate())
    return stmt.subquery(name)


def refresh(workspace, engine, limit=512, *, reconcile=False):
    """Seed one keyset window and verify at most one batch using one checkout.

    Writers invalidate by upserting the same rows in ascending source-ID order.
    Concurrent writers therefore either precede the verifier's snapshot or
    dirty its results when they commit. Worker ownership is per database.
    """
    if workspace not in ("healthcare", "life"):
        raise ValueError("Unknown stock workspace")
    life = workspace == "life"
    source = _source(life)
    fields = _fields(life)
    limit = max(1, min(1024, int(limit)))
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout='200ms'"))
        conn.execute(text("SET LOCAL statement_timeout='6s'"))
        progress = conn.execute(text("""SELECT seeded_through, initialized
            FROM stock_projection_progress WHERE id=1 FOR UPDATE SKIP LOCKED""")).first()
        if progress is None:
            return 0
        if not progress.initialized:
            page = conn.execute(text("""SELECT id FROM inventory_receipt_locations
                WHERE id > :cursor ORDER BY id LIMIT :n"""),
                {"cursor": progress.seeded_through if progress.seeded_through is not None else -(2**63),
                 "n": limit}).scalars().all()
            if page:
                conn.execute(text("""INSERT INTO stock_position_balances(allocation_id)
                    SELECT unnest(CAST(:ids AS bigint[])) ORDER BY 1
                    ON CONFLICT(allocation_id) DO NOTHING"""), {"ids": page})
            conn.execute(text("""UPDATE stock_projection_progress
                SET seeded_through=:last, initialized=:done WHERE id=1"""),
                {"last": page[-1] if page else progress.seeded_through, "done": len(page) < limit})
        overdue = "TRUE" if reconcile else "verified_at < now()-interval '6 hours'"
        rows = conn.execute(text(f"""SELECT *, (verified_at IS NOT NULL AND
                    (valid_until IS NULL OR valid_until>now())) AS current_row
                FROM stock_position_balances
                WHERE verified_at IS NULL OR valid_until<=now() OR {overdue}
                ORDER BY allocation_id LIMIT :n FOR UPDATE SKIP LOCKED"""), {"n": limit}).mappings().all()
        if not rows:
            return 0
        ids = [r["allocation_id"] for r in rows]
        stmt = source._ledger_location_balance_subquery(
            allocation_ids=ids, **({} if life else {"as_of": date.min}))
        ledger = {r.allocation_id: tuple(r) for r in conn.execute(select(stmt))}
        values = {r.allocation_id: tuple(r) for r in conn.execute(
            text("SELECT * FROM apx_ledger_0327(CAST(:ids AS bigint[]))"), {"ids": ids})}
        if ledger != values or set(ledger) != set(ids):
            raise RuntimeError(f"{workspace}: stock verification failed for batch starting at {ids[0]}")
        drift = [r["allocation_id"] for r in rows if r["current_row"] and
                 tuple(r[k] for k in fields) != ledger[r["allocation_id"]]]
        if drift:
            log.warning("%s: correcting %s derived balances, first position %s",
                        workspace, len(drift), drift[0])
            conn.execute(text("""INSERT INTO stock_projection_repairs(allocation_id,previous_check,reason)
                SELECT allocation_id, verified_at, 'ledger_mismatch' FROM stock_position_balances
                WHERE allocation_id = ANY(CAST(:ids AS bigint[]))"""), {"ids": drift})
        reservation = import_module(source.__package__ + ".position_reservations")
        deadlines = dict(conn.execute(reservation.reservation_deadlines_statement(ids)).all())
        assignments = ", ".join(f"{key}=v.{key}" for key in fields[1:])
        conn.execute(text(f"""UPDATE stock_position_balances p SET
                {assignments}, verified_at=now(), valid_until=deadlines.until
            FROM apx_ledger_0327(CAST(:ids AS bigint[])) v
            JOIN unnest(CAST(:ids AS bigint[]),CAST(:expires AS timestamptz[]))
                 AS deadlines(allocation_id, until) ON deadlines.allocation_id=v.allocation_id
            WHERE p.allocation_id=v.allocation_id"""),
            {"ids": ids, "expires": [deadlines.get(key) for key in ids]})
        conn.execute(text("""UPDATE stock_projection_progress SET last_checked_at=now(),
            checked_rows=checked_rows+:checked, repaired_rows=repaired_rows+:fixed WHERE id=1"""),
            {"checked": len(ids), "fixed": len(drift)})
        return len(ids)


def install(combined):
    """Start one lightweight round-robin verifier per serving process."""
    if not _enabled() or getattr(combined, "_stock_worker", None):
        return
    workspaces = [(key, app) for key, app in combined.applications.items()
                  if key in ("healthcare", "life") and not app.testing]
    if not workspaces:
        return

    def run():
        from .background import draining
        while not draining.is_set():
            active = False
            for workspace, app in workspaces:
                try:
                    from .traffic_control import background_slot
                    with background_slot(app) as admitted:
                        if not admitted:
                            continue
                        with app.app_context():
                            check = app.extensions.get("apex_schema_check")
                            if check is None or not check.verified():
                                continue
                            engine = _source(workspace == "life").db.engine
                            active |= bool(refresh(workspace, engine, limit=128))
                except Exception as exc:
                    log.warning("%s stock verification deferred (%s).", workspace, type(exc).__name__)
            draining.wait(1 if active else 12)

    combined._stock_worker = threading.Thread(target=run, daemon=True, name="apex-stock-verifier")
    combined._stock_worker.start()
