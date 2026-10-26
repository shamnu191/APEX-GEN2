#!/usr/bin/env python3
"""Read-only preflight for APEX's ORIGINAL deployed 20261020_0090 path plus Historical Openings 0099.

Protects DB business records and revision history. Does not stamp or migrate.
The subsequent actual migration is executed by gunicorn only AFTER passing.
"""
import ast,hashlib,os,sys
from pathlib import Path
from sqlalchemy import create_engine,text
from sqlalchemy.engine import make_url

ROOT=Path(__file__).resolve().parents[2]
HISTORIC_FINGERPRINTS={'20261019_0088_legacy_warehouse_multi_batch_recovery.py': '84cd7bf89d9c1b97af6a2fa0e306c22ee79feaba36b8431188e3f1f48d8acd6e', '20261020_0089_po_ready_module_and_legacy_compat.py': '955e831bc1f66b22361b37d1d589d7507dbc40acf3e2f0b162a363b2d6de06a2', '20261020_0090_hospital_master_codes.py': '8afe6905996dc2a57870f4656a0d1e978129cc3e1a334974d7c8391505ed5f1b'}
CHAIN=['20261020_0090', '20261025_0091', '20261025_0092', '20261025_0093', '20261025_0094', '20261025_0095', '20261025_0096', '20261025_0097', '20261025_0098', '20261026_0099']


def verify_local_versions():
    versions=ROOT/'migrations'/'versions'
    found={}
    parents=set()
    for path in versions.glob('*.py'):
        tree=ast.parse(path.read_text('utf-8'),filename=str(path))
        assigns={}
        for node in tree.body:
            if isinstance(node,ast.Assign):
                for target in node.targets:
                    if isinstance(target,ast.Name) and target.id in ('revision','down_revision'):
                        assigns[target.id]=ast.literal_eval(node.value)
            if isinstance(node,ast.AnnAssign) and isinstance(node.target,ast.Name) and node.target.id in ('revision','down_revision'):
                assigns[node.target.id]=ast.literal_eval(node.value)
        rev=assigns.get('revision')
        if not rev or rev in found:
            raise RuntimeError('Missing or duplicate migration revision: '+str(rev))
        found[rev]=(path,assigns.get('down_revision'))
    if len(found)!=99:
        raise RuntimeError('Expected exactly 99 migration scripts; found '+str(len(found))+' (stale or missing files)')
    for rev,(path,parent) in found.items():
        if parent is not None:
            if not isinstance(parent,str) or parent not in found:
                raise RuntimeError('Unknown migration parent: '+str(parent)+' for '+rev)
            parents.add(parent)
    if set(found)-parents!={'20261026_0099'}:
        raise RuntimeError('Unexpected migration head: '+str(set(found)-parents))
    for name,digest in HISTORIC_FINGERPRINTS.items():
        path=versions/name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise RuntimeError('Historical migration modified or missing: '+name)
    # Verify every migration is exactly the reviewed build version. This stops
    # accidental overlay of Variant B 0088-0097 scripts in the GitHub folder.
    import json
    manifest_file = ROOT / 'app' / 'core' / 'migration_fingerprints.json'
    expected = json.loads(manifest_file.read_text('utf-8'))
    filenames = {path.name for path, _ in found.values()}
    if filenames != set(expected):
        raise RuntimeError('Migration files differ from reviewed 0099 production package')
    for name, digest in expected.items():
        path = versions / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError('Migration hash mismatch: ' + name)
    for prev, nxt in zip(CHAIN, CHAIN[1:]):
        if nxt not in found or found[nxt][1] != prev:
            raise RuntimeError('Incompatible 0090-0099 migration path at ' + nxt)
    return found


def table_exists(conn,table):
    return conn.scalar(text('SELECT to_regclass(:table) IS NOT NULL'),{'table':'public.'+table})


def column_exists(conn,table,column):
    return bool(conn.scalar(text("""SELECT 1 FROM information_schema.columns
        WHERE table_schema='public' AND table_name=:tab AND column_name=:col
        LIMIT 1"""),{'tab':table,'col':column}))


def constraint_exists(conn,table,con):
    return bool(conn.scalar(text("""SELECT 1 FROM pg_constraint
        WHERE conrelid = to_regclass(:tab) AND conname=:con LIMIT 1"""),
        {'tab':'public.'+table,'con':con}))


def check_database(conn):
    revisions=list(conn.scalars(text('SELECT version_num FROM alembic_version')))
    if len(revisions)!=1:
        raise RuntimeError('Expected exactly one Alembic revision')
    current=revisions[0]
    print('APEX database preflight: revision '+current,flush=True)
    if current not in CHAIN:
        raise RuntimeError('This build only supports the verified original production 0090 branch, and its new successors. Do not stamp/reset.')
    required_tables=['hospitals','hospital_item_codes','purchase_order_ready_events',
        'inbound_receipt_batches','navigation_main_module_overrides']
    for table in required_tables:
        if not table_exists(conn,table):
            raise RuntimeError('Original production 0090 baseline missing table: '+table)
    if not column_exists(conn,'navigation_main_module_overrides','sort_order_override'):
        raise RuntimeError('Original PO-Ready baseline missing sort_order_override')
    if not constraint_exists(conn,'inbound_receipt_batches','uq_inbound_receipt_batches_wr_lot_identity'):
        raise RuntimeError('Original production multi-batch constraint missing')
    # The Hospital and PO readiness tables had the exact same DDL in the
    # two competing branches, which is why they must not be recreated.
    need_by_revision=[
        ('20261025_0091','warehouse_stock_holdings','id'),
        ('20261025_0092','warehouse_holding_actions','id'),
        ('20261025_0093','purchase_orders','planned_etd'),
        ('20261025_0094','locations','aisle_name'),
        ('20261025_0095','po_types','id'),
        ('20261025_0096','admin_action_reversals','id'),
        ('20261025_0097','table_layouts','id'),
        ('20261025_0098','users','staff_access'),
    ]
    for rev,table,column in need_by_revision:
        idx=CHAIN.index(rev)
        present=table_exists(conn,table) and column_exists(conn,table,column)
        if CHAIN.index(current)>=idx and not present:
            raise RuntimeError('Current revision '+current+' is missing expected schema '+table+'.'+column)
        if CHAIN.index(current)<idx and present:
            raise RuntimeError('Pre-existing '+table+'.'+column+' conflicts with unapplied migration '+rev)
    # New 0098 columns are unique to this compatibility path. Their presence
    # at revision 0097 is evidence the differently numbered Variant B 0097
    # might already be applied. Do not run these changes twice.
    final_cols = [
        ('users', 'staff_access'),
        ('users', 'sidebar_collapsed'),
        ('users', 'sidebar_preference_version'),
        ('sales_profiles', 'enabled'),
        ('stock_activities', 'internal_quantity'),
        ('stock_activities', 'from_inventory_allocation_id'),
        ('stock_activities', 'to_inventory_allocation_id'),
        ('transfer_out_returns', 'idempotency_key'),
        ('transfer_out_returns', 'request_hash'),
        ('warehouse_stock_holding_positions', 'physical_moved_at'),
        ('warehouse_stock_holding_positions', 'movement_activity_id'),
        ('warehouse_stock_holding_positions', 'return_location_id'),
        ('warehouse_holding_action_lines', 'movement_activity_id'),
        ('warehouse_holding_action_lines', 'destination_allocation_id'),
        ('warehouse_holding_action_lines', 'destination_location_id'),
    ]
    already_applied = CHAIN.index(current) >= CHAIN.index('20261025_0098')
    for table,col in final_cols:
        present = column_exists(conn, table, col)
        if already_applied and not present:
            raise RuntimeError('0098 revision missing expected column '+table+'.'+col)
        if not already_applied and present:
            raise RuntimeError('Unapplied 0098 column already present '+table+'.'+col+'; stop to prevent duplicate migration')
    if CHAIN.index(current) >= CHAIN.index('20261025_0091'):
        old_unique = constraint_exists(conn, 'warehouse_stock_holding_positions', 'uq_whhp_line_position')
        if old_unique == already_applied:
            raise RuntimeError('0098 Holding unique constraint has unexpected state')
    # Historical Remaining 0099 adds six new tables but never manufactures
    # historical quantities. Block partial or manually-created lookalike tables.
    historical_tables = (
        'operations_opening_import_batches',
        'operations_opening_import_rows',
        'operations_historical_openings',
        'operations_opening_invoice_matches',
        'operations_opening_corrections',
        'operations_opening_import_invoice_selections',
    )
    historical_applied = CHAIN.index(current) >= CHAIN.index('20261026_0099')
    for tab in historical_tables:
        present = table_exists(conn, tab)
        if present != historical_applied:
            raise RuntimeError('Historical Openings 0099 schema/revision mismatch: ' + tab)
    if historical_applied:
        for table, col in (
            ('operations_historical_openings', 'historical_invoiced_qty'),
            ('operations_opening_import_rows', 'imported_remaining_qty'),
            ('operations_opening_invoice_matches', 'invoice_line_id'),
            ('operations_opening_import_invoice_selections', 'invoice_line_id'),
        ):
            if not column_exists(conn, table, col):
                raise RuntimeError('0099 revision missing '+table+'.'+col)
    return current


def main():
    try:
        verify_local_versions()
        raw=os.environ.get('DATABASE_URL','')
        url=make_url(raw)
        if url.drivername not in ('postgresql','postgresql+psycopg'):
            raise RuntimeError('DATABASE_URL must point to the managed PostgreSQL database')
        engine=create_engine(url.set(drivername='postgresql+psycopg'),connect_args={'connect_timeout':8})
        try:
            with engine.connect() as c:
                c.execute(text('SET TRANSACTION READ ONLY'))
                c.execute(text("SET LOCAL statement_timeout='60000ms'"))
                check_database(c)
                c.rollback()
        finally:
            engine.dispose()
        print('APEX database preflight: PASS (read-only)',flush=True)
        return 0
    except Exception as exc:
        print('APEX database preflight: BLOCKED ('+type(exc).__name__+'): '+str(exc).splitlines()[0][:250],file=sys.stderr,flush=True)
        return 3

if __name__=='__main__':
    raise SystemExit(main())
