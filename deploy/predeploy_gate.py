"""Read-only deployment checks and explicitly enabled two-database upgrades.

Normal web startup always invokes --check. Only a separately configured
PRE_DEPLOY job may invoke --migrate with APEX_AUTO_MIGRATE=true. Each target is
validated before either is changed; no reset, stamp, downgrade or Factory
history transfer is performed here.

Reciprocal pairing is checked read-only from the two existing status reports.
Use --require-pairing for a strict release check. Normal startup still permits
an authorized administrator to review a missing pair; affected Life updates
remain fail-closed and no peer row is created or overwritten by this gate.
"""
from __future__ import annotations

import argparse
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


def _validate_guarantee_letter_asset():
    # The approved original artwork is shared by Allocation and Warehouse GL.
    # Detect exclusions or replacement before either database is upgraded.
    relative = "SIERRA_HEALTHCARE/app/resources/guarantee/sierra_healthcare_letterhead.pdf"
    path = ROOT / relative
    if not path.is_file():
        raise GateError(f"Missing required Guarantee Letter asset: {relative}. Retain the approved bundled letterhead.")
    expected = "10da686c9b50b777bb9d8fbebaa0ebd129026f0e74b736a20003983eaa1f206d"
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise GateError(f"Modified Guarantee Letter asset: {relative}. Restore the intact approved release asset.")


def _validate_excel_template_assets():
    # These approved workbook downloads must be present in the Git checkout
    # and Docker image. Do not pin hashes: future reviewed templates may change.
    templates = (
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


def _cli(workspace, command, *arguments, json_result=True):
    # A separate process prevents frozen `app.*` migration aliases from ever
    # leaking from one independent workspace into the other.
    process = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "database.py"), workspace,
         command, *arguments],
        cwd=ROOT, capture_output=True, text=True, timeout=1800,
        env={**os.environ, "INTERCOMPANY_AUTODELIVER": "false"},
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
    try:
        _validate_packaged_reference_data()
        _validate_invoice_pdf_assets()
        _validate_guarantee_letter_asset()
        _validate_excel_template_assets()
        _validate_business_cache_assets()
        from apex_runtime.configuration import production, boolean_setting, validate_targets
        from apex_runtime.database import digest, validate_source_integrity

        sources = {workspace: validate_source_integrity(workspace) for workspace in WORKSPACES}
        if args.source_only:
            print(json.dumps({"build": "0321", "sources": sources}, indent=2))
            return 0
        validate_targets()
        if args.migrate and not boolean_setting("APEX_AUTO_MIGRATE", False):
            raise GateError("Forward migrations require APEX_AUTO_MIGRATE=true in the authorized PRE_DEPLOY job.")

        # No writes occur until BOTH independent database reports pass.
        reports = {workspace: _cli(workspace, "status") for workspace in WORKSPACES}
        _validate_pair(reports, require_expected_names=args.migrate or (production() and not args.audit),
                       require_schema_contract=not args.audit)
        if args.migrate:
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
                    preview = {"review": report, "sha256": digest(report)}
                    path = Path(directory) / f"{workspace}.json"
                    path.write_text(json.dumps(preview, indent=2), encoding="utf-8")
                    path.chmod(0o600)
                    print(f"Applying {len(report['pending'])} reviewed forward migrations for {workspace}.", flush=True)
                    _cli(workspace, "apply", "--file", str(path), "--confirm", preview["sha256"],
                         "--expected-database", report["database"], "--allow-remote", json_result=False)
            reports = {workspace: _cli(workspace, "status") for workspace in WORKSPACES}
            _validate_pair(reports, require_expected_names=True)
        if not args.audit:
            _require_ready(reports)
        result = {"build": "0321", "mode": "migrate" if args.migrate else "audit" if args.audit else "check",
                  "sources": sources, "databases": reports}
        pairing = result['user_access_pairing'] = _pairing_diagnostics(reports)
        for issue in pairing['issues']:
            print(f"User Access [{issue['code']}]: {issue['message']}", file=sys.stderr)
        if not pairing['ready']:
            print(pairing['next_step'], file=sys.stderr)
        if args.require_pairing and not pairing['ready']:
            print(json.dumps(result, indent=2))
            raise GateError('Reciprocal database pairing/signing verification failed. Review the reported direction and existing identity evidence; no pairing was changed.')
        reconciliation = {workspace: _reconcile_notifications(workspace) for workspace in WORKSPACES} if args.migrate else None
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


if __name__ == "__main__":
    raise SystemExit(main())
