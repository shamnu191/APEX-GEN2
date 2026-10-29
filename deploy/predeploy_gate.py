#!/usr/bin/env python3
"""APEX GEN2 read-only production migration compatibility gate.

Never edits tables, user rows, or alembic_version. Raises on unknown history.
Run as: python -m deploy.predeploy_gate [--check-source]
"""
from __future__ import annotations
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import sys

from sqlalchemy import create_engine, text, inspect
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "deploy" / "migration_manifest.json"


def check_source():
    manifest = json.loads(MANIFEST.read_text("utf-8"))
    versions = ROOT / "migrations" / "versions"
    expected = manifest["file_sha256"]
    actual = {p.name for p in versions.glob("*.py")}
    if actual != set(expected):
        raise RuntimeError(f"Migration files do not match reviewed package: unexpected {sorted(actual-set(expected))}; missing {sorted(set(expected)-actual)}. Stop; do not stamp/reset.")
    revs = {}
    for name, digest in expected.items():
        path = versions / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError("Migration file changed: " + name + ". Do not overwrite historical migrations.")
        assignments = {}
        for node in ast.parse(path.read_text("utf-8")).body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in ("revision", "down_revision"):
                        assignments[target.id] = ast.literal_eval(node.value)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id in ("revision", "down_revision"):
                assignments[node.target.id] = ast.literal_eval(node.value)
        rev = assignments.get("revision")
        if not rev or rev in revs:
            raise RuntimeError("Duplicate or missing migration revision: " + str(rev))
        revs[rev] = assignments.get("down_revision")
    chain = manifest["chain"]
    if len(chain) != len(revs) or chain[-1] != manifest["head"]:
        raise RuntimeError("Migration history manifest does not match this application")
    for index, rev in enumerate(chain):
        if rev not in revs or revs[rev] != (chain[index-1] if index else None):
            raise RuntimeError("Broken migration chain at " + rev)
    return manifest


def check_database(manifest):
    raw_url = os.environ.get("DATABASE_URL", "")
    if not raw_url:
        raise RuntimeError("DATABASE_URL is not configured. DigitalOcean PostgreSQL binding is required.")
    url = make_url(raw_url)
    if url.drivername not in {"postgresql", "postgresql+psycopg"}:
        raise RuntimeError("Only one centralized PostgreSQL DATABASE_URL is supported.")
    url = url.set(drivername="postgresql+psycopg")
    engine = create_engine(url, connect_args={"connect_timeout": 10}, pool_pre_ping=True)
    try:
        # Read-only DB transaction; never write any application/schema records.
        with engine.connect() as connection:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            connection.execute(text("SET LOCAL lock_timeout = '2s'"))
            connection.execute(text("SET LOCAL statement_timeout = '20s'"))
            schema = connection.execute(text("SELECT current_schema()" )).scalar_one()
            if schema != "public":
                raise RuntimeError("Expected canonical public schema; unexpected search_path/schema")
            tables = set(inspect(connection).get_table_names(schema="public"))
            if "alembic_version" not in tables:
                raise RuntimeError("Missing alembic_version. Cannot auto-initialize/reset a production database.")
            current = list(connection.execute(text("SELECT version_num FROM public.alembic_version")).scalars())
            if len(current) != 1:
                raise RuntimeError("Expected exactly one active Alembic revision; found " + str(len(current)))
            revision = current[0]
            chain = manifest["chain"]
            if revision not in chain:
                raise RuntimeError("Database revision " + revision + " is NOT in the supplied code history. Do not stamp/reset; recover the matching build.")
            index = chain.index(revision)
            def at_or_after(rev): return index >= chain.index(rev)
            def exists(table): return table in tables
            def column_exists(table,col):
                return bool(connection.execute(text("SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name=:table AND column_name=:col)"),{"table":table,"col":col}).scalar_one())
            if at_or_after("20261019_0088"):
                if not exists("purchase_order_ready_events") or not column_exists("navigation_main_module_overrides", "sort_order_override"):
                    raise RuntimeError("0088 source schema fingerprint missing. This database used a different 0088 migration history.")
            if at_or_after("20261020_0089"):
                if not exists("hospitals") or not exists("hospital_item_codes"):
                    raise RuntimeError("0089 hospital master fingerprint missing. Conflicting historical migration variant.")
            if at_or_after("20261022_0090"):
                has_a = all(exists(t) for t in ("warehouse_stock_holdings","warehouse_stock_holding_lines","warehouse_stock_holding_positions","warehouse_stock_holding_transfers"))
                has_b = all(exists(t) for t in ("warehouse_holdings","warehouse_holding_lines","warehouse_holding_transfer_lines"))
                if at_or_after("20261022_0091"):
                    if not has_a or not exists("warehouse_holding_actions"):
                        raise RuntimeError("0091+ warehouse holding lineage is missing or different from this source. Do not force migration.")
                elif has_a == has_b:
                    raise RuntimeError("0090 warehouse holding A/B schema is missing, partial, or mixed. Stop for provenance review.")
                else:
                    # The authentic 0091 migration independently validates variant B
                    # balances/constraints and reconciles it transactionally if safe.
                    print("APEX read-only preflight: 0090 warehouse schema variant " + ("A" if has_a else "B"),flush=True)
            if at_or_after("20261025_0098"):
                if not exists("operations_historical_openings") or not exists("operations_opening_import_batches"):
                    raise RuntimeError("0098 Historical Openings schema missing. A different 0098 may have been applied.")
            if at_or_after("20261026_0099"):
                if not exists("operations_import_file_chunks") or not exists("operations_import_workers"):
                    raise RuntimeError("0099 Durable Import schema missing. Database uses a different 0099 revision.")
            if at_or_after("20261027_0103_compat"):
                required = ("sales_order_approvals","delivery_offer_revisions", "legacy_0102_delivery_replacement_groups", "legacy_0102_delivery_replacement_mappings")
                if not all(exists(t) for t in required):
                    raise RuntimeError("0103 canonical compatibility schema not found; do not stamp/merge histories.")
            if at_or_after("20261028_0107_response"):
                if not (column_exists("supplier_response_lines", "response_recorded") and column_exists("supplier_confirmation_events", "response_mode") and column_exists("supplier_confirmation_event_lines", "shortfall_qty")):
                    raise RuntimeError("0107 supplier confirmation schema missing.")
            connection.rollback()
        print("APEX read-only preflight PASSED: DB revision="+revision+", source head="+manifest["head"],flush=True)
        if revision != manifest["head"]:
            print("APEX note: " + str(len(manifest["chain"])-index-1) + " forward migration(s) pending; test on isolated restored backup before production.",flush=True)
    finally:
        engine.dispose()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-source",action="store_true",help="Check migration scripts/hashes only, do not connect to a DB")
    args=parser.parse_args(argv)
    try:
        manifest=check_source()
        print("APEX migration source verified: "+str(len(manifest["chain"]))+" scripts; head="+manifest["head"],flush=True)
        if not args.check_source:
            check_database(manifest)
        return 0
    except Exception as exc:
        print("APEX PREDEPLOY BLOCKED: "+str(exc),file=sys.stderr,flush=True)
        print("No database changes were made by preflight. Do not stamp, reset, or bypass this check.",file=sys.stderr,flush=True)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
