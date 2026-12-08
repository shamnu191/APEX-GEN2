"""Read-only deployment checks and explicitly enabled two-database upgrades.

Normal web startup always invokes --check. Only a separately configured
PRE_DEPLOY job may invoke --migrate with APEX_AUTO_MIGRATE=true. Each target is
validated before either is changed; no reset, stamp, downgrade or Factory
history transfer is performed here.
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

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
WORKSPACES = ("healthcare", "life")
EXPECTED_NAMES = {
    "healthcare": "HEALTHCARE_EXPECTED_DATABASE",
    "life": "LIFE_EXPECTED_DATABASE",
}


class GateError(RuntimeError):
    """An actionable, credential-free deployment failure."""


def _validate_packaged_catalog():
    # Required by Life 0016 and runtime custom-unit validation. Check before
    # any database operation, including the Healthcare migration, and during
    # the Docker image's existing --source-only gate. Keep the reviewed digest
    # identical to the immutable life_0016_item_units revision.
    relative = "SIERRA_LIFE/app/data/uom_catalog_0292.json"
    expected = "3fdced06443edf03719b0a48a83d4e4262fee2a0cdfd21ffd4499f43b903ac23"
    try:
        payload = (ROOT / relative).read_bytes()
    except OSError:
        raise GateError(f"Required packaged Life UOM catalog missing or unreadable: {relative}. Check Git and Docker ignore rules before migrating.") from None
    if hashlib.sha256(payload).hexdigest() != expected:
        raise GateError(f"Required packaged Life UOM catalog failed its reviewed SHA256 check: {relative}.")
    try:
        rows = json.loads(payload)["units"]
        codes = {row["code"] for row in rows}
    except (ValueError, TypeError, KeyError):
        raise GateError(f"Invalid packaged Life UOM catalog: {relative}.") from None
    if len(rows) != 2144 or len(codes) != 2144:
        raise GateError(f"Unexpected count or duplicate codes in packaged Life UOM catalog: {relative}.")
    return {"path": relative, "sha256": expected, "units": len(rows)}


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
            raise GateError(f"{workspace} differs from {EXPECTED_NAMES[workspace]}.")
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
            raise GateError(f"{workspace} failed its required schema contract; inspect its read-only status and do not stamp its revision.")


def _require_ready(reports):
    for workspace, report in reports.items():
        if not report.get("schema_ready"):
            raise GateError(
                f"{workspace} is not schema-ready. Review its status and complete the "
                "authorized pre-deploy migrations before starting this build."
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
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env", override=False)
    try:
        catalog = _validate_packaged_catalog()
        from apex_runtime.configuration import production, boolean_setting, validate_targets
        from apex_runtime.database import digest, validate_source_integrity

        sources = {workspace: validate_source_integrity(workspace) for workspace in WORKSPACES}
        if args.source_only:
            print(json.dumps({"build": "0293", "sources": sources, "life_uom_catalog": catalog}, indent=2))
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
        reconciliation = {workspace: _reconcile_notifications(workspace) for workspace in WORKSPACES} if args.migrate else None
        result = {"build": "0293", "mode": "migrate" if args.migrate else "audit" if args.audit else "check",
                  "sources": sources, "life_uom_catalog": catalog, "databases": reports}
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
