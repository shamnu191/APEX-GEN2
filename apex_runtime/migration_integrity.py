"""Validate immutable migration packages without importing or connecting to the ERP.

The uploaded local history and the historical DigitalOcean history are separate
packages. A matching revision label alone does not prove that they are the same
history. Neither package is repaired, removed, stamped or rewritten here.
"""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    import sys
    sys.path.insert(0,str(ROOT))
    __package__ = 'apex_runtime'

LOCAL_TREES = (
    "SIERRA_HEALTHCARE/migrations",
    "SIERRA_LIFE/migrations",
    "SIERRA_LIFE/migrations_life",
    "SIERRA_HEALTHCARE/migrations_life",
)
CLOUD_TREE = "SIERRA_HEALTHCARE/migrations_cloud"
SHARED_INPUTS = (
    "apex_runtime/signal_schema_0330.py",
    "apex_runtime/notification_schema_0337.py",
    "apex_runtime/attention_0327.py",
    "apex_runtime/performance_0327.py",
    "apex_runtime/report_indexes_0327.py",
    "apex_runtime/stock_projection_0327.py",
    "apex_runtime/pairing_migration_0305.py",
    "apex_runtime/access_migration_0295.py",
    "apex_runtime/catalog_data/access_0295.json",
    "apex_runtime/business_cache_migration_0304.py",
    "apex_runtime/catalog_data/business_cache_sources_0304.json",
)


def _files(root, directories):
    return {
        path.relative_to(root).as_posix()
        for directory in directories
        for path in ((root / directory,) if (root / directory).is_file() else (root / directory).rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
        and path.suffix not in {".pyc", ".pyo"}
    }


def verify_manifest(root, manifest_name, directories):
    """Reject absent, changed and additional migration files before any DB access."""
    root = Path(root).resolve()
    manifest_path = root / manifest_name
    if not manifest_path.is_file():
        raise ValueError(f"Missing migration integrity manifest: {manifest_name}.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError(f"Invalid migration integrity manifest: {manifest_name}.")
    expected = set(manifest)
    actual = _files(root, directories)
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    if missing or extra:
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing[:5]))
        if extra:
            details.append("unexpected: " + ", ".join(extra[:5]))
        raise ValueError("Migration files do not match this complete release (" + "; ".join(details) + "). Extract into a clean folder; do not delete applied history.")
    for relative, expected_hash in sorted(manifest.items()):
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError("Migration package contains an unsafe path.")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected_hash:
            raise ValueError(f"Modified historical migration file: {relative}. Use the intact complete release.")
    return len(manifest)


def records_for(directory):
    """Parse revision assignments without executing migration modules."""
    records = {}
    for path in sorted((Path(directory) / "versions").glob("*.py")):
        fields = {}
        for statement in ast.parse(path.read_text(encoding="utf-8"), filename=str(path)).body:
            if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
                continue
            targets = [statement.target] if isinstance(statement, ast.AnnAssign) else statement.targets
            for target in targets:
                if isinstance(target, ast.Name) and target.id in {"revision", "down_revision", "depends_on"}:
                    fields[target.id] = ast.literal_eval(statement.value)
        revision = fields.get("revision")
        if revision is None:
            if path.name != "__init__.py":
                raise ValueError(f"Migration has no literal revision identifier: {path.name}.")
            continue
        if not isinstance(revision, str) or not revision:
            raise ValueError(f"Invalid migration revision identifier: {path.name}.")
        if revision in records:
            raise ValueError(f"Duplicate migration revision {revision}: {records[revision]['file']} and {path.name}.")
        def references(key):
            value = fields.get(key)
            values = (value,) if isinstance(value, str) else tuple(value or ())
            if not all(isinstance(item, str) and item for item in values):
                raise ValueError(f"Invalid migration dependency: {path.name}.")
            return values
        records[revision] = {"file": path.name, "parents": references("down_revision"), "depends": references("depends_on")}
    if not records:
        raise ValueError(f"No migration revisions found in {Path(directory).name}.")
    return records


def graph(directory):
    records = records_for(directory)
    parents = {parent for record in records.values() for parent in record["parents"]}
    dependencies = parents | {parent for record in records.values() for parent in record["depends"]}
    missing = sorted(dependencies - records.keys())
    if missing:
        raise ValueError("Missing migration dependencies: " + ", ".join(missing) + ".")
    heads = sorted(records.keys() - parents)
    bases = sorted(revision for revision, record in records.items() if not record["parents"])
    if len(heads) != 1 or len(bases) != 1:
        raise ValueError("Unexpected migration branches; exactly one base and one head are required.")
    visited, visiting = set(), set()
    def visit(revision):
        if revision in visiting:
            raise ValueError("Cycle in migration dependency graph.")
        if revision in visited:
            return
        visiting.add(revision)
        for parent in records[revision]["parents"] + records[revision]["depends"]:
            visit(parent)
        visiting.remove(revision)
        visited.add(revision)
    for revision in records:
        visit(revision)
    return {"revision_count": len(records), "base": bases[0], "head": heads[0]}


def verify_sources(root=ROOT):
    root = Path(root)
    count = verify_manifest(root, "MIGRATION_FILES_SHA256.json", LOCAL_TREES + SHARED_INPUTS)
    profiles = {
        "healthcare_local": graph(root / LOCAL_TREES[0]),
        "life_retained_history": graph(root / LOCAL_TREES[1]),
        "life": graph(root / LOCAL_TREES[2]),
        "healthcare_retained_life_history": graph(root / LOCAL_TREES[3]),
    }
    cloud_manifest = root / "MIGRATION_CLOUD_FILES_SHA256.json"
    if cloud_manifest.exists() or (root / CLOUD_TREE).exists():
        count += verify_manifest(root, cloud_manifest.name, (CLOUD_TREE,) + SHARED_INPUTS)
        profiles["healthcare_cloud"] = graph(root / CLOUD_TREE)
    from .evolution import lineage
    for workspace, tree in (('healthcare', LOCAL_TREES[0]), ('life', LOCAL_TREES[2]), ('healthcare', CLOUD_TREE)):
        if (root/tree).is_dir():
            lineage(workspace, root/tree)
    if (root/CLOUD_TREE).is_dir():
        if lineage('healthcare', root/LOCAL_TREES[0]) != lineage('healthcare', root/CLOUD_TREE):
            raise ValueError('Divergent Healthcare application expansion histories.')
    return {"source_integrity": "verified", "verified_file_count": count, "histories": profiles}


def main():
    try:
        print(json.dumps(verify_sources(), indent=2))
        return 0
    except Exception as exc:
        print("STOP: " + str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
