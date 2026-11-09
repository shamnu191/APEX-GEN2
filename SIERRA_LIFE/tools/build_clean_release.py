#!/usr/bin/env python3
"""Build a full APEX source release without accumulated generated evidence.

Conservative: keep unknown files; protect all runtime/migration assets and test
source/fixtures. Exclude known generated artifacts only. No database access.
The output ZIP and audit manifest must be OUTSIDE the source tree.
"""
from __future__ import annotations
import argparse, hashlib, json, re, sys, zipfile
from collections import Counter
from pathlib import Path

GENERATED_TEST_PARTS = {
    'browser_evidence','regression_browser_evidence','comparison','results',
    'reporting_3d_evidence','reporting_3d_browser','order_etd_aisle_browser',
    'targeted_corrections_browser','troubleshooting','baseline','after','before',
    'run_results','screenshots','test-results','playwright-report','profiling',
}
GENERATED_JSON = {
    'PACKAGED_FILE_SHA256.json','after_results.json','aisle_loss_reproduction.json',
    'alembic_source_history.json','analytics_compiled_sql.json','baseline_results.json',
    'browser.json','delivered_file_hashes.json','file_hash_manifest.json','file_manifest.json',
    'final_audit_summary.json','final_results.json','final_source_audit.json','final_test_results.json',
    'legacy_results.json','metadata_after.json','metadata_baseline.json','metadata_diff.json',
    'offline.json','offline_initial.json','oldbrowser.json','original_file_hash_comparison.json',
    'package_file_manifest.json','package_manifest.json','package_verification.json',
    'preflight_source.json','protected_modules.json','protected_source_audit.json','results.json',
    'source_audit.json','source_integrity.json','source_integrity_manifest.json',
    'standalone_before_after.json','static_and_preservation.json','summary_0.json','summary_10.json',
    'test_results.json','test_summary.json','verification_summary.json',
}
ROOT_GENERATED = {
    'DELIVERY_FILE_MANIFEST.json','verification_inventory_template.xlsx','verification_item_template.xlsx',
    'APEX_ORDER_REQUEST_LOGO_PREVIEW.png','MW_ENTRANCE_LEFT_TO_RIGHT_VERIFICATION.png',
    'MW_KP_ORDER_FIX_TOP_VIEW.png','MW_K_ONLY_SINGLE_POST_K_PAIRED_VERIFICATION.png',
    'MW_PHYSICAL_LAYOUT_CORRECTION_TOP_VIEW.png','MW_SKETCH_LAYOUT_TOP_VIEW_VERIFICATION.png',
    'TASKS_NOTIFICATIONS_PRODUCTION_DIFF.txt','WAREHOUSE_ALLOCATION_PARTIAL_FIX_STATUS.md',
    'PHASE1_RUNTIME_TEST_NOTE.txt',
}
CACHE_PARTS={'__pycache__','.pytest_cache','.mypy_cache','.ruff_cache','.git','.venv','venv','node_modules','htmlcov','verification_logs'}
TEST_SOURCE_SUFFIXES={'.py','.js','.cjs','.mjs','.ts','.sh','.bat','.ps1'}
GENERATED_BROWSER_HTML = {
    'tests/apex_gen2_order_request_logo_fixture.html',
    'tests/profile_task_status_browser_fixture.html',
    'tests/operations_browser_fixture.html',
    'tests/operations_entry_id_compact_fixture.html',
    'tests/operations_table_upload_fixture.html',
}


def exclusion_reason(relative: Path) -> str | None:
    parts=relative.parts;name=relative.name;ext=relative.suffix.lower()
    if any(part in CACHE_PARTS for part in parts):return 'cache, environment or generated log directory'
    if parts[0] == 'instance':return 'local runtime files and saved import previews'
    if ext == '.log':return 'generated run log'
    if ext in {'.zip','.7z','.tar','.tgz','.gz'}:return 'nested archive/intermediate build'
    if ext in {'.pyc','.pyo'} or name=='.coverage':return 'compiled/intermediate output'
    if name=='.env' or name.startswith('.env.') and name not in {'.env.example','.env.sample','.env.template'}:
        return 'local environment/secret file'
    if name in {'id_rsa','id_ed25519'} or ext in {'.key','.p12','.pfx'}:return 'local private credential material'
    if ext in {'.dump','.backup','.db','.sqlite','.sqlite3'}:return 'local database/backup artifact'
    if parts[0] == 'docs' and name.endswith('_VERIFICATION_SUMMARY.json'):
        return 'historical generated test result summary'
    # Do not infer that a logo, official workbook or business asset is disposable.
    if parts[0] in {'app','migrations','migrations_life','templates','static','assets','docs','fixtures'}:return None
    # Keep source even when inside a verification tree or named test/verify.
    if ext in TEST_SOURCE_SUFFIXES:return None
    # The retained Python browser checks generate these rendered output pages.
    # Preserve maintained fixture source, but do not ship accumulated test HTML.
    if relative.as_posix() in GENERATED_BROWSER_HTML:return 'generated historical browser HTML'
    if parts[0]=='tests':return None
    if parts[0] in {'verification','validation'}:
        if any(part in GENERATED_TEST_PARTS for part in parts[1:-1]):return 'generated test evidence directory'
        if ext in {'.log','.png','.jpg','.jpeg','.webp','.diff','.trace'}:return 'generated browser/log/diagnostic evidence'
        if name in GENERATED_JSON:return 'generated result/metadata manifest'
        if name in {'full_scope_fixture.xlsx','migration_0094_offline.sql','initial_aggregate_recheck_notes.txt'}:
            return 'generated sample or intermediate diagnostic'
    if len(parts)==1:
        if re.fullmatch(r'BUILD_MANIFEST_[0-9]+\.json',name):return 'historical generated build manifest'
        if name.endswith('_IMPLEMENTATION_AND_TESTS.md'):return 'historical release test report; current report is in docs'
        if name in ROOT_GENERATED:return 'known generated preview/sample/manifest'
        if ext=='.log':return 'generated run log'
        if ext in {'.md','.txt'} and re.search(r'(?:_REPORT|_VERIFICATION|_CHANGED_FILES|_CHANGED_PRODUCTION_FILES|_VERIFICATION_LOG|_PYTEST.*ATTEMPT|_POSTGRESQL_TEST_ATTEMPT|_REGRESSION)(?:\b|_)',relative.stem,re.I):
            return 'historical generated report or change list'
    if ext in {'.zip','.7z','.tar','.tgz','.gz'}:return 'nested archive/intermediate build'
    return None


def sha(data: bytes) -> str:return hashlib.sha256(data).hexdigest()


def build(source: Path, output: Path, manifest: Path) -> dict:
    source=source.resolve();output=output.resolve();manifest=manifest.resolve()
    if not source.is_dir():raise ValueError('Source project directory does not exist.')
    for target in (output,manifest):
        if target==source or source in target.parents:raise ValueError('ZIP and audit manifest must be outside the source tree.')
    required=('app/__init__.py','app/extensions.py','requirements.txt','run.py','alembic.ini','migrations/env.py','migrations/script.py.mako')
    for name in required:
        if not (source/name).is_file():raise ValueError(f'Required application file missing: {name}')
    included=[];excluded=[]
    for path in sorted(source.rglob('*')):
        if not path.is_file():continue
        if path.is_symlink():raise ValueError(f'Refusing symlink in source: {path.relative_to(source)}')
        relative=path.relative_to(source);reason=exclusion_reason(relative)
        if reason:excluded.append({'path':relative.as_posix(),'reason':reason,'bytes':path.stat().st_size});continue
        data=path.read_bytes();included.append({'path':relative.as_posix(),'bytes':len(data),'sha256':sha(data)})
    if not any(x['path'].startswith('migrations/versions/') and x['path'].endswith('.py') for x in included):
        raise ValueError('Migration history missing.')
    output.parent.mkdir(parents=True,exist_ok=True);manifest.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for entry in included:archive.write(source/entry['path'],f'{source.name}/{entry["path"]}')
    with zipfile.ZipFile(output) as archive:
        bad=archive.testzip()
        if bad:raise ValueError(f'ZIP CRC failed: {bad}')
        for entry in included:
            if sha(archive.read(f'{source.name}/{entry["path"]}'))!=entry['sha256']:raise ValueError(f'ZIP content mismatch: {entry["path"]}')
    result={'zip_name':output.name,'zip_bytes':output.stat().st_size,'zip_sha256':sha(output.read_bytes()),
            'included_count':len(included),'excluded_count':len(excluded),
            'excluded_bytes':sum(x['bytes'] for x in excluded),
            'excluded_categories':dict(Counter(x['reason'] for x in excluded)),
            'included':included,'excluded':excluded}
    manifest.write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--manifest',type=Path,required=True)
    args=parser.parse_args()
    try:
        result=build(args.source,args.output,args.manifest)
        print(json.dumps({key:result[key] for key in ('zip_name','zip_bytes','zip_sha256','included_count','excluded_count','excluded_categories')},indent=2))
        return 0
    except (OSError,ValueError,zipfile.BadZipFile) as error:
        print(f'Clean package build failed: {error}',file=sys.stderr);return 1

if __name__=='__main__':raise SystemExit(main())
