"""Dependency-free source audit. Never connects to a database or pushes Git.

python -m deploy.source_check
python -m deploy.source_check --clean-known-extras  # prompts before archiving
"""
from __future__ import annotations
import argparse
import ast
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "deploy" / "migration_manifest.json"


def digest(path: Path) -> str:
    # Git on Windows may change CRLF. This changes no Python semantics.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def revision_metadata(path: Path) -> dict:
    data = {}
    for node in ast.parse(path.read_text(encoding="utf-8-sig")).body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        for target in targets:
            if isinstance(target, ast.Name) and target.id in {"revision", "down_revision", "depends_on", "branch_labels"}:
                data[target.id] = ast.literal_eval(node.value)
    return data


def inspect_source(root: Path = ROOT) -> dict:
    manifest = json.loads((root / "deploy/migration_manifest.json").read_text(encoding="utf-8"))
    expected = manifest["sha256_lf"]
    if any(Path(name).name != name or not name.endswith(".py") for name in expected):
        raise RuntimeError("Unsafe migration manifest path.")
    folder = root / "migrations/versions"
    paths = {p.name: p for p in folder.glob("*.py")}
    missing = sorted(set(expected) - set(paths))
    changed = sorted(name for name in set(expected) & set(paths) if paths[name].is_symlink() or digest(paths[name]) != expected[name])
    extras = sorted(set(paths) - set(expected))
    known = manifest.get("known_alternate_files", {})
    safe_extras = sorted(name for name in extras if not paths[name].is_symlink() and digest(paths[name]) in known.get(name, []))
    nested = sorted(str(p.relative_to(folder)) for p in folder.rglob("*.py") if p.parent != folder and "__pycache__" not in p.parts)
    chain_errors = []
    revisions = {}
    if not missing and not changed:
        for name in expected:
            info = revision_metadata(paths[name])
            rev = info.get("revision")
            if not isinstance(rev, str) or rev in revisions:
                chain_errors.append("Duplicate/missing revision: " + name)
            elif len(rev) > 32:
                chain_errors.append("Revision exceeds Alembic's 32-character version column: " + rev)
            else:
                revisions[rev] = info.get("down_revision")
            if info.get("depends_on") or info.get("branch_labels"):
                chain_errors.append("Unexpected dependency/branch metadata: " + name)
        chain = manifest["chain"]
        if len(set(chain)) != len(chain) or len(chain) != len(expected) or chain[-1] != manifest["head"]:
            chain_errors.append("Manifest chain is not one complete unique history.")
        for index, rev in enumerate(chain):
            if rev not in revisions or revisions[rev] != (chain[index - 1] if index else None):
                chain_errors.append("Incorrect/missing parent at " + rev)
    runtime_errors = []
    for relative, expected_hash in manifest.get("deployment_sha256_lf", {}).items():
        candidate = Path(relative)
        if candidate.is_absolute() or ".." in candidate.parts or "\\" in relative:
            runtime_errors.append("Unsafe deployment manifest path.")
            continue
        path = root / candidate
        if not path.is_file() or path.is_symlink():
            runtime_errors.append("Missing/unsafe deployment file: " + relative)
        elif digest(path) != expected_hash:
            runtime_errors.append("Mixed/modified deployment file: " + relative)
    return {"manifest": manifest, "missing": missing, "changed": changed,
            "extras": extras, "safe_extras": safe_extras, "nested": nested,
            "chain_errors": chain_errors, "runtime_errors": runtime_errors}


def check_source(root: Path = ROOT) -> dict:
    result = inspect_source(root)
    errors = []
    for key in ("missing", "changed", "extras", "nested", "chain_errors", "runtime_errors"):
        if result[key]:
            errors.append(key + ": " + ", ".join(result[key]))
    if errors:
        raise RuntimeError("Migration source mismatch. " + " | ".join(errors) +
                           ". Use APEX_CHECK_BEFORE_PUSH.bat locally; never stamp/reset the database.")
    return result["manifest"]


def archive_known_extras(root: Path, report: dict) -> Path:
    if any(report[k] for k in ("missing", "changed", "nested", "chain_errors", "runtime_errors")):
        raise RuntimeError("Required migration files must be intact before cleanup.")
    if not report["extras"] or report["extras"] != report["safe_extras"]:
        raise RuntimeError("Unknown or changed extra migrations need manual review; nothing was moved.")
    if not (root / ".git").exists():
        raise RuntimeError("Run cleanup inside the existing local Git repository, not in the extracted download.")
    # Recheck every byte just before modifying local source files.
    current = inspect_source(root)
    if any(current[k] != report[k] for k in ("missing", "changed", "extras", "safe_extras", "nested", "chain_errors", "runtime_errors")):
        raise RuntimeError("Files changed during review. Start the check again.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    backup = root.parent / ("APEX_MIGRATION_ARCHIVE_" + stamp)
    backup.mkdir(exist_ok=False)
    moved = []
    try:
        for name in report["extras"]:
            old = root / "migrations/versions" / name
            shutil.move(str(old), str(backup / name))
            moved.append(name)
        check_source(root)
        (backup / "README.txt").write_text("Local source archive only. No database was contacted or modified.\n"
            "Archived known alternate migration files:\n" + "\n".join(moved) + "\n", encoding="utf-8")
    except Exception:
        for name in reversed(moved):
            shutil.move(str(backup / name), str(root / "migrations/versions" / name))
        raise
    return backup


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clean-known-extras", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = inspect_source()
        for key in ("missing", "changed", "extras", "nested", "chain_errors", "runtime_errors"):
            if report[key]:
                print(key.upper() + ":", *report[key], sep="\n  ", flush=True)
        if report["extras"] and args.clean_known_extras:
            if any(report[k] for k in ("missing", "changed", "nested", "chain_errors", "runtime_errors")) or report["extras"] != report["safe_extras"]:
                raise RuntimeError("Cleanup refused: unknown or changed migrations. Restore the exact package; no database repair is needed for source mismatches.")
            print("These are verified alternate LOCAL migration files. They will be moved to an archive OUTSIDE this repository.")
            print(".git, .env, data, backups and PostgreSQL will NOT be changed. No commit or push is performed.")
            if input("Type ARCHIVE to proceed, or Enter to cancel: ").strip() != "ARCHIVE":
                print("Cancelled; nothing changed.")
                return 1
            print("ARCHIVE:", archive_known_extras(ROOT, report))
        manifest = check_source()
        print(f"SOURCE CHECK PASSED: {len(manifest['chain'])} migrations; head={manifest['head']}")
        print("No database connection was made. Review Git changes before commit/push.")
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        print("SOURCE CHECK STOPPED:", str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
