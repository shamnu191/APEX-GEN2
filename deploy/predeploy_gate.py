"""Read-only deployment checks and explicitly enabled two-database upgrades.

Normal web startup always invokes --check. Only a separately configured
PRE_DEPLOY job may invoke --migrate with APEX_AUTO_MIGRATE=true. Each target is
validated before either is changed; no reset, stamp, downgrade or Factory
history transfer is performed here.

Reciprocal pairing is checked read-only from the two existing status reports.
Production requires reciprocal pairing at startup and before either migration.
The existing Stage 2 command handles compatibility, expansion and code rollback.
"""
from __future__ import annotations

import argparse
import ast
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
WORKSPACES = ("healthcare", "life")
EXPECTED_NAMES = {
    "healthcare": "HEALTHCARE_EXPECTED_DATABASE",
    "life": "LIFE_EXPECTED_DATABASE",
}


class GateError(RuntimeError):
    """An actionable, credential-free deployment failure."""


def _validate_packaged_reference_data():
    # This immutable input is also verified by life_0016_item_units. Check it
    # offline so a packaging exclusion is reported during the Docker build,
    # before starting any database migration or application process.
    relative = "SIERRA_LIFE/app/data/uom_catalog_0292.json"
    path = ROOT / relative
    if not path.is_file():
        raise GateError(f"Missing required Life reference catalog: {relative}. Use the intact complete release and retain its packaging exceptions.")
    expected = "3fdced06443edf03719b0a48a83d4e4262fee2a0cdfd21ffd4499f43b903ac23"
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise GateError(f"Modified Life reference catalog: {relative}. Use the intact complete release.")


def _validate_invoice_pdf_assets():
    # Bilingual PDF resources are immutable release inputs. Check them before
    # either database can be changed, including in buildpack deployments.
    directory = ROOT / "SIERRA_HEALTHCARE/app/resources/invoice/fonts"
    expected = {
        "LICENSE.txt": "0d212e1431ce43cc4c1aa287a0681ccf4bc1efe69d1678e6d8abd4d17ac6650f",
        "NotoNaskhArabic-Bold.ttf": "b5cbcb561b4b540ff11d7b6934577dbbbbb9e1d152d47f6f31f19176d58ff39c",
        "NotoNaskhArabic-Regular.ttf": "8c67eaa2f0086872628fc3f7f760386f83c8be5c5e9a1ba3a38891237b2ac7cb",
        "NotoSans-Bold.ttf": "e83493c945848ecd4a9ad0f6d19164541a0d3e23a9c952304a00a46e00272ac5",
        "NotoSans-Regular.ttf": "89c3c497f618fdaa0b2d1e98fef93582f28c71debd2c4a8cdf41f190ced2909d",
    }
    for filename, digest in expected.items():
        path = directory / filename
        if not path.is_file():
            raise GateError(f"Missing required invoice PDF asset: {path.relative_to(ROOT)}. Retain the bundled font resources.")
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise GateError(f"Modified invoice PDF asset: {path.relative_to(ROOT)}. Use the intact complete release.")


def _validate_excel_template_assets():
    # These approved workbook downloads must be present in the Git checkout
    # and Docker image. Do not pin hashes: future reviewed templates may change.
    if not (ROOT / "SIERRA_HEALTHCARE/app/modules/asn_booking/excel_import.py").is_file():
        raise GateError("Missing the ASN Excel import service.")
    templates = (
        "SIERRA_HEALTHCARE/app/modules/delivery_requests/assets/ASN_Template(1).xlsx",
        "SIERRA_HEALTHCARE/app/modules/asn_booking/assets/ASN_Booking_Template_0386.xlsx",
        "SIERRA_HEALTHCARE/app/modules/invoices/assets/APEX_GEN2_Invoice_Upload_Template_Updated.xlsx",
        "SIERRA_HEALTHCARE/app/modules/operations/assets/Sales_PO_38_Column_Template.xlsx",
    )
    for relative in templates:
        path = ROOT / relative
        if not path.is_file():
            raise GateError(f"Missing required Excel template: {relative}. Retain the Git packaging exceptions.")
        try:
            with zipfile.ZipFile(path) as workbook:
                if not {"[Content_Types].xml", "xl/workbook.xml"}.issubset(workbook.namelist()) or workbook.testzip() is not None:
                    raise ValueError("Incomplete workbook")
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
            raise GateError(f"Invalid packaged Excel template: {relative}. Use the intact complete release.") from exc


def _validate_business_cache_assets():
    # The Build 0304 registry is a reviewed source artifact, not mutable user
    # data. The frozen migration source inventory is independently covered by
    # both migration integrity manifests. Detect missing or damaged registry
    # content during the Docker build, before applying either database upgrade.
    relative = "apex_runtime/catalog_data/business_cache_0304.json"
    path = ROOT / relative
    if not path.is_file():
        raise GateError(f"Missing required business cache registry: {relative}. Use the intact complete release.")
    if hashlib.sha256(path.read_bytes()).hexdigest() != "6c8e93a35964bb8eb179b27e6d8de5b66aa4164bf0811abbdcfdf3b6657e4838":
        raise GateError(f"Modified business cache registry: {relative}. Use the intact complete release.")


def _validate_packaged_document_sources():
    # Docker builds have no app configuration, database credentials or
    # Microsoft credentials. Check the document source inventory and Python
    # syntax without importing either workspace's application package.
    from deploy.package import REQUIRED
    paths = sorted(name for name in REQUIRED
                   if name.startswith('apex_runtime/documents/')
                   or name.endswith('/permanent_uploads.py'))
    for relative in paths:
        path = ROOT / relative
        if not path.is_file():
            raise GateError(f"Missing permanent document source: {relative}.")
        if path.suffix == '.py':
            try:
                tree = ast.parse(path.read_bytes(), filename=relative)
            except SyntaxError:
                raise GateError(f"Invalid permanent document Python source: {relative}.") from None
            if path.name == 'permanent_uploads.py' and not any(
                    isinstance(node, ast.Assign) and any(
                        isinstance(target, ast.Name) and target.id == 'DOCUMENTS'
                        for target in node.targets)
                    for node in tree.body):
                raise GateError(f"Missing document declaration: {relative}.")


def _cli(workspace, command, *arguments, json_result=True):
    # A separate process prevents frozen `app.*` migration aliases from ever
    # leaking from one independent workspace into the other.
    process = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "database.py"), workspace,
         command, *arguments],
        cwd=ROOT, capture_output=True, text=True, timeout=1800,
        env={**os.environ, "INTERCOMPANY_AUTODELIVER": "false",
             **({"PGOPTIONS":os.getenv('PGOPTIONS','')+' -c lock_timeout=4000 -c statement_timeout=90000'}
                if command == 'apply' else {})},
    )
    if process.returncode:
        # The database CLI deliberately sanitizes SQL/driver exceptions. Only
        # its explicit STOP line is allowed into deployment logs.
        safe = next((line for line in reversed(process.stderr.splitlines())
                     if line.startswith("STOP:") and "://" not in line), "")
        detail = f" {safe}" if safe else ""
        raise GateError(
            f"{workspace} {command} stopped (exit {process.returncode}).{detail} "
            f"Run python tools/database.py {workspace} status for target details."
        )
    if not json_result:
        return None
    try:
        return json.loads(process.stdout)
    except (ValueError, TypeError):
        raise GateError(f"{workspace} returned an invalid database-check result.") from None


def _validate_pair(reports, *, require_expected_names, require_schema_contract=True):
    identities = set()
    targets = set()
    for workspace in WORKSPACES:
        report = reports[workspace]
        if report.get("workspace") != workspace:
            raise GateError("A database check returned the wrong workspace.")
        expected = os.getenv(EXPECTED_NAMES[workspace], "").strip()
        if require_expected_names and not expected:
            raise GateError(f"Set {EXPECTED_NAMES[workspace]} to the independently verified database name.")
        if expected and report.get("database") != expected:
            raise GateError(f"{workspace} connected database {report.get('database')!r} differs from {EXPECTED_NAMES[workspace]}={expected!r}.")
        target = (report.get("server_address"), report.get("server_port"), report.get("database"))
        if target in targets:
            raise GateError("Both connections resolved to the same PostgreSQL database.")
        targets.add(target)
        identity = report.get("identity")
        if identity:
            if identity.get("workspace") != workspace:
                raise GateError(f"{workspace} has an opposite-workspace identity.")
            instance = identity.get("instance_id")
            if not instance or instance in identities:
                raise GateError("Workspace database instance identities must be present and distinct.")
            identities.add(instance)
        if require_schema_contract and (report.get("missing_columns") or report.get("schema_problems")):
            details = '; '.join((report.get('schema_problems', []) + report.get('missing_columns', []))[:4])[:700]
            raise GateError(f"{workspace} failed its required schema contract: {details}. Inspect its read-only status and do not stamp its revision.")


def _serialize(stack):
    import psycopg
    from apex_runtime.configuration import database_url
    sessions = {}
    # Component-private session locks cover BOTH reviews, both independent
    # Alembic commits, and verification. No DDL transaction spans databases.
    for workspace in WORKSPACES:
        target=database_url(workspace).set(drivername='postgresql')
        conn=stack.enter_context(psycopg.connect(target.render_as_string(hide_password=False),
                        autocommit=True,connect_timeout=5,application_name='apex-migration-coordinator'))
        sessions[workspace] = conn
        if not conn.execute('SELECT pg_try_advisory_lock(337, 20261217)').fetchone()[0]:
            raise GateError('Another paired migration is running. Retry after it completes.')

    return sessions


def _serving_protocol(sessions, reports):
    """A live guard on the original strict -> compatible handoff.

    Reuse the existing dedicated action listeners. Session names are a rollout
    safety interlock only. All cryptographic and structural checks still apply.
    Fail before DDL if a strict worker is visible in either database.
    """
    from apex_runtime.evolution import BASE
    for workspace, conn in sessions.items():
        report = reports[workspace]
        if conn.info.dbname != report['database']:
            raise GateError('Coordinator target differs from the reviewed database.')
        current = conn.execute("""SELECT instance_id::text FROM public.apex_database_identity
                WHERE id=1 AND workspace=%s""", (workspace,)).fetchone()
        if not current or current[0] != report['identity']['instance_id']:
            raise GateError('Deployment coordinator identity changed.')
        legacy = ['apex_'+role+'_'+workspace for role in ('actions','signal','gen2')]
        old, online = conn.execute("""
            SELECT count(*) FILTER (WHERE application_name=ANY(%s)),
                   count(*) FILTER (WHERE application_name=%s)
            FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()
            """, (legacy,legacy[0]+':expand1')).fetchone()
        if old:
            raise GateError(f'{workspace}: strict APEX sessions still connected. Keep the compatibility release serving until they drain.')
        if report['revisions']==[BASE[workspace]] and not online:
            raise GateError(f'{workspace}: cannot see the serving compatibility listener. Deploy the compatibility application first and verify direct database connectivity.')


def _contracts(reports, allow_prior):
    from apex_runtime.evolution import check_plan
    for key, report in reports.items():
        revisions = report['revisions']
        if (not report.get('online_contract') or not report.get('identity')
                or len(revisions)!=1 or len(report['source_heads'])!=1
                or not check_plan(key, revisions[0], report['pending'], report['source_heads'][0],
                                  report.get('verified_ahead'))
                or (report['pending'] and not allow_prior)):
            raise GateError(f'{key} is outside the verified upgrade path or has pending migrations.')
    if any(r['pending'] for r in reports.values()) and any(r.get('verified_ahead') for r in reports.values()):
        raise GateError('A rollback build may not apply pending migrations to the other database.')
    if not reports['life'].get('factory_cutover_verified'):
        raise GateError('Life history transition must already be verified.')
    if not _pairing_diagnostics(reports)['ready']:
        raise GateError('Both database identities, reciprocal pairing and signing configuration are required before cutover. Run --audit for details.')


def _require_ready(reports):
    for workspace, report in reports.items():
        if not report.get("schema_ready"):
            raise GateError(
                f"{workspace} is not schema-ready. Review its status and complete the "
                "authorized pre-deploy migrations before starting this build."
            )


def _pairing_diagnostics(reports):
    """Reuse status metadata; no extra SQL, HTTP request or nonce insertion."""
    from apex_runtime.pairing_report import evaluate_reports

    def configured(value, minimum):
        return (len(value) >= minimum and 'CHANGE_ME' not in value.upper()
                and not value.startswith('KEEP_YOUR_EXISTING_'))

    explicit_transport = os.getenv('FEDERATION_SERVICE_KEY') or ''
    return evaluate_reports(
        reports,
        expected_databases={workspace: os.getenv(EXPECTED_NAMES[workspace], '').strip()
                            for workspace in WORKSPACES},
        signing={
            'intercompany_ready': configured(os.getenv('INTERCOMPANY_SIGNING_KEY', ''), 32),
            'transport_ready': (configured(explicit_transport, 32) if explicit_transport else
                                configured(os.getenv('SECRET_KEY', ''), 16)),
            'transport_key_source': 'explicit' if explicit_transport else 'derived_from_secret_key',
        },
    )


def _reconcile_notifications(workspace):
    process = subprocess.run(
        [sys.executable, str(ROOT / 'tools' / 'reconcile_notifications.py'), workspace],
        cwd=ROOT, capture_output=True, text=True, timeout=1800,
        env={**os.environ, 'INTERCOMPANY_AUTODELIVER': 'false'},
    )
    if process.returncode:
        # The notification CLI already sanitizes errors and writes a credential-
        # free STOP line. Expose that precise reason instead of hiding it, while
        # never copying arbitrary subprocess output into deployment logs.
        safe = next((line.strip() for line in reversed(process.stderr.splitlines())
                     if line.startswith('STOP:') and '://' not in line), '')
        detail = (' ' + safe[:360]) if safe else ''
        raise GateError(
            f'{workspace} notification reconciliation stopped.{detail} Its committed checkpoints '
            'are preserved; rerun the authorized pre-deploy job after resolving the failure. '
            'No historical notification email is sent by reconciliation.'
        )
    try:
        result = json.loads(process.stdout)
    except (ValueError, TypeError):
        raise GateError(f'{workspace} returned an invalid notification reconciliation result.') from None
    if result.get('workspace') != workspace or result.get('complete') is not True:
        raise GateError(f'{workspace} notification reconciliation did not complete.')
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="read-only startup check (default)")
    mode.add_argument("--audit", action="store_true", help="read-only status; permits pending migrations")
    mode.add_argument("--source-only", action="store_true", help="verify packaged migration files without connecting")
    mode.add_argument("--migrate", action="store_true", help="explicitly enabled forward migrations in a PRE_DEPLOY job")
    parser.add_argument("--require-pairing", action="store_true",
                        help="also require reciprocal peer identities and signing configuration; never repairs a pairing")
    args = parser.parse_args(argv)
    if args.source_only and args.require_pairing:
        parser.error('--require-pairing requires database status and cannot be combined with --source-only')
    load_dotenv(ROOT / ".env", override=False)
    stack=ExitStack()
    try:
        from deploy.app_spec import validate_package
        validate_package()
        _validate_packaged_reference_data()
        _validate_invoice_pdf_assets()
        _validate_excel_template_assets()
        _validate_business_cache_assets()
        _validate_packaged_document_sources()
        from apex_runtime.source_validation import validate_source_integrity
        from apex_runtime.release import BUILD, COMPATIBILITY_ONLY
        sources = {workspace: validate_source_integrity(workspace) for workspace in WORKSPACES}
        if args.source_only:
            print(json.dumps({"build": BUILD, "sources": sources}, indent=2))
            return 0
        # Runtime-only imports may load application configuration. Never
        # require production secrets or initialize ERP/Graph in the Docker build.
        from apex_runtime.configuration import production, boolean_setting, validate_targets
        from apex_runtime.database import digest
        from apex_runtime.documents.registry import diagnostics, deploy as sync_documents
        for workspace in WORKSPACES:
            diagnostics(workspace)
        from apex_runtime.overlap import stage
        if stage() != 'release':
            raise GateError('Use the existing Stage 2 service and PRE_DEPLOY commands.')
        strict = args.require_pairing or args.migrate or (production() and not args.audit)
        validate_targets()
        if production() and not args.migrate and boolean_setting('APEX_AUTO_MIGRATE',False):
            raise GateError('APEX_AUTO_MIGRATE must be false outside the migration job.')
        if args.migrate and not boolean_setting("APEX_AUTO_MIGRATE",False):
            raise GateError("Only the enabled PRE_DEPLOY job may migrate.")
        if args.migrate:
            sessions = _serialize(stack)
        # No writes occur until BOTH independent database reports pass.
        reports = {workspace: _cli(workspace, "status") for workspace in WORKSPACES}
        _validate_pair(reports, require_expected_names=args.migrate or (production() and not args.audit),
                       require_schema_contract=not args.audit)
        if strict:
            _contracts(reports, args.migrate or args.audit)
        if args.migrate:
            pending = any(r['pending'] for r in reports.values())
            if pending and COMPATIBILITY_ONLY:
                raise GateError('This compatibility package cannot migrate either workspace.')
            if not pending:
                print('Both workspace contracts verified. No schema changes.', file=sys.stderr, flush=True)
            if pending and production():
                _serving_protocol(sessions,reports)
            if production() and not reports['healthcare'].get('revisions'):
                raise GateError(
                    'The existing production Healthcare database has no applied revision. '
                    'Refusing to initialize it automatically; verify the connection and '
                    'preserve the existing production database. Fresh test databases use '
                    'the separately reviewed tools/database.py initialization procedure.'
                )
            with tempfile.TemporaryDirectory(prefix="apex-reviewed-deploy-") as directory:
                for workspace in WORKSPACES:
                    report = reports[workspace]
                    if not report.get("pending"):
                        continue
                    if production():
                        _serving_protocol(sessions,reports)
                    preview = {"review": report, "sha256": digest(report)}
                    path = Path(directory) / f"{workspace}.json"
                    path.write_text(json.dumps(preview, indent=2), encoding="utf-8")
                    path.chmod(0o600)
                    print(f"Applying {len(report['pending'])} reviewed forward migrations for {workspace}.", flush=True)
                    _cli(workspace, "apply", "--file", str(path), "--confirm", preview["sha256"],
                         "--expected-database", report["database"], "--allow-remote",
                         "--coordinator", str(sessions[workspace].info.backend_pid), json_result=False)
            if pending:
                checked = {workspace: _cli(workspace, "status") for workspace in WORKSPACES}
                _validate_pair(checked, require_expected_names=True)
                for key, report in checked.items():
                    if (report['identity'] != reports[key]['identity']
                            or report['database'] != reports[key]['database']
                            or report['revisions'] != reports[key]['source_heads']):
                        raise GateError(f'{key} migration did not finish at the reviewed target.')
                reports = checked
                _contracts(reports, False)
        if not args.audit:
            _require_ready(reports)
        result = {"build": BUILD, "mode": "migrate" if args.migrate else "audit" if args.audit else "check",
                  "sources": sources, "databases": reports}
        pairing = result['user_access_pairing'] = _pairing_diagnostics(reports)
        for issue in pairing['issues']:
            print(f"User Access [{issue['code']}]: {issue['message']}", file=sys.stderr)
        if not pairing['ready']:
            print(pairing['next_step'], file=sys.stderr)
        if strict and not pairing['ready']:
            print(json.dumps(result, indent=2))
            raise GateError('Reciprocal database pairing/signing verification failed. Review the reported direction and existing identity evidence; no pairing was changed.')
        reconcile = (args.migrate and not COMPATIBILITY_ONLY
                     and not any(r.get('verified_ahead') for r in reports.values()))
        if reconcile:
            result['document_registry_updates'] = {w: sync_documents(w) for w in WORKSPACES}
            from deploy.reference_indexes import prepare
            result['reference_indexes'] = {w: prepare(sessions[w], w) for w in WORKSPACES}
        elif args.check:
            for w in WORKSPACES:
                sync_documents(w,verify_only=True)
            result['document_registry_verified'] = True
        reconciliation = {workspace: _reconcile_notifications(workspace) for workspace in WORKSPACES} if reconcile else None
        if reconciliation is not None:
            result['notification_reconciliation'] = reconciliation
        print(json.dumps(result, indent=2))
        if not reports["life"].get("factory_cutover_verified"):
            print("Life Factory history transition is not verified. Its business pages remain blocked; "
                  "follow the separately reviewed Factory transition procedure.", file=sys.stderr)
        return 0
    except subprocess.TimeoutExpired:
        print("STOP: A database operation exceeded its deployment time limit. Check both targets before retrying.", file=sys.stderr)
        return 2
    except (GateError, ValueError, RuntimeError) as exc:
        print("STOP:", str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"STOP: Deployment check failed ({type(exc).__name__}); no connection credentials were printed.", file=sys.stderr)
        return 2
    finally:
        stack.close()


if __name__ == "__main__":
    raise SystemExit(main())
