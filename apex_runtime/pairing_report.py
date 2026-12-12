"""Credential-free, read-only evaluation of two already-collected DB reports.

This module never opens a connection, imports either workspace application,
delivers an event or modifies a peer. Deployment checks reuse their existing
independent status snapshots; authenticated runtime verification is separate.
"""
from __future__ import annotations

from uuid import UUID

WORKSPACES = ("healthcare", "life")
LABELS = {"healthcare": "Sierra Healthcare", "life": "Sierra Life"}


def _uuid(value):
    try:
        return str(UUID(str(value))) if value else None
    except (ValueError, TypeError, AttributeError):
        return None


def evaluate_reports(reports, *, expected_databases=None, signing=None):
    """Compare immutable instance identities and both directional peer rows.

    ``reports`` is keyed by workspace and uses ``database.status`` fields.
    Optional ``signing`` contains booleans/source labels, never key material.
    Missing information is reported as unverified, never interpreted as proof.
    """
    expected_databases = expected_databases or {}
    issues, instances, peers, databases = [], {}, {}, {}
    structural = True

    def issue(code, workspace, message, *, expected=None, actual=None):
        item = {"code": code, "workspace": workspace, "message": message}
        if expected is not None:
            item["expected"] = expected
        if actual is not None:
            item["actual"] = actual
        issues.append(item)

    targets = {}
    for workspace in WORKSPACES:
        label = LABELS[workspace]
        other = "life" if workspace == "healthcare" else "healthcare"
        report = reports.get(workspace) or {}
        database = report.get("database")
        databases[workspace] = database
        if report.get("workspace") != workspace:
            structural = False
            issue("workspace.report_mismatch", workspace,
                  f"{label}: the database report does not belong to this workspace.")
        expected = expected_databases.get(workspace)
        if expected and database != expected:
            structural = False
            issue("database.name_mismatch", workspace,
                  f"{label}: connected database {database!r} differs from reviewed database {expected!r}.",
                  expected=expected, actual=database)
        if database:
            target = (report.get("server_address"), report.get("server_port"), database)
            if target in targets:
                structural = False
                issue("database.same_target", workspace,
                      "Both workspace connections resolve to the same PostgreSQL database. Correct the configured connection; do not repair peer rows.")
            targets[target] = workspace
        identity = report.get("identity") or {}
        instance = _uuid(identity.get("instance_id"))
        instances[workspace] = instance
        if not identity:
            structural = False
            issue("database.identity_missing", workspace,
                  f"{label}: the permanent database identity is missing. Verify the connection and migration state; pairing repair must not create or replace this identity.")
        elif identity.get("workspace") != workspace:
            structural = False
            issue("database.identity_owner_mismatch", workspace,
                  f"{label}: the permanent identity belongs to {identity.get('workspace')!r}. Correct the connection; do not change the identity.",
                  expected=workspace, actual=identity.get("workspace"))
        elif not instance:
            structural = False
            issue("database.identity_invalid", workspace,
                  f"{label}: its permanent instance identity is not a valid UUID. Review existing identity evidence; no identity was changed.")
        elif str(identity.get("instance_id")) != instance:
            structural = False
            issue("database.identity_noncanonical", workspace,
                  f"{label}: its reported database identity is not a canonical UUID. Collect a fresh database report; no identity was changed.")

        access = report.get("user_access_schema") or {}
        peer = _uuid(access.get("peer_instance"))
        peers[workspace] = peer
        if any(access.get(field) is None for field in (
                "peer_table_present", "peer_columns_present", "peer_workspace_indexed", "peer_identity_unique")):
            structural = False
            issue("pairing.schema_unverified", workspace,
                  f"{label}: this report lacks the current pairing table/index checks. Collect a fresh read-only status with this build.")
        if access.get("peer_table_present") is False:
            structural = False
            issue("pairing.peer_table_missing", workspace,
                  f"{label}: intercompany_peers is missing. Complete the reviewed workspace migrations before reviewing a pair.")
        elif access.get("peer_columns_present") is False:
            structural = False
            issue("pairing.peer_columns_missing", workspace,
                  f"{label}: intercompany_peers is incomplete. Review the actual schema and migrations; do not stamp revisions.")
        elif not access.get("peer_instance"):
            structural = False
            issue("pairing.peer_missing", workspace,
                  f"{label}: no peer record exists for {LABELS[other]}. Review a pairing repair against both permanent instance identities.")
        elif not peer:
            structural = False
            issue("pairing.peer_identity_invalid", workspace,
                  f"{label}: the saved {LABELS[other]} peer identity is not a valid UUID. A reviewed repair is required.")
        elif str(access.get("peer_instance")) != peer:
            structural = False
            issue("pairing.peer_identity_noncanonical", workspace,
                  f"{label}: the saved {LABELS[other]} peer UUID is not in canonical lowercase form. Signed envelopes use exact identity strings; review the original peer and history before correction.",
                  expected=peer, actual=str(access.get("peer_instance")))
        elif peer == instance:
            structural = False
            issue("pairing.self_reference", workspace,
                  f"{label}: its {LABELS[other]} peer points to its own instance {instance}. No peer was changed.", actual=peer)
        if access.get("peer_workspace_indexed") is False:
            structural = False
            issue("pairing.workspace_index_missing", workspace,
                  f"{label}: the unique workspace lookup key on intercompany_peers is missing. Repair the reviewed schema before pairing.")
        if access.get("peer_identity_unique") is False:
            structural = False
            issue("pairing.identity_constraint_missing", workspace,
                  f"{label}: the unique peer instance identity constraint is missing. Repair the reviewed schema before pairing.")
        if access.get("unexpected_peer_workspaces"):
            structural = False
            issue("pairing.unexpected_peer_workspace", workspace,
                  f"{label}: intercompany_peers contains a row for its own or an unsupported workspace. Review the retained peer records; no row was removed.",
                  actual=access["unexpected_peer_workspaces"])

    if instances.get("healthcare") and instances["healthcare"] == instances.get("life"):
        structural = False
        issue("database.identity_collision", None,
              "The two database connections have the same permanent instance UUID. Verify database ownership and restore history; pairing repair must not regenerate an identity.",
              actual=instances["healthcare"])
    for workspace in WORKSPACES:
        other = "life" if workspace == "healthcare" else "healthcare"
        if peers.get(workspace) and instances.get(other) and peers[workspace] != instances[other]:
            structural = False
            issue("pairing.peer_mismatch", workspace,
                  f"{LABELS[workspace]} recognizes {peers[workspace]} as {LABELS[other]}, but the connected {LABELS[other]} instance is {instances[other]}. An existing conflicting pair must be explicitly reviewed; it was not overwritten.",
                  expected=instances[other], actual=peers[workspace])

    reciprocal = bool(structural and all(instances.values()) and
                      peers.get("healthcare") == instances.get("life") and
                      peers.get("life") == instances.get("healthcare"))
    signing_report = None
    if signing is not None:
        signing_report = {
            "intercompany_ready": signing.get("intercompany_ready") is True,
            "transport_ready": signing.get("transport_ready") is True,
            "transport_key_source": signing.get("transport_key_source", "unknown"),
            "authenticated_round_trip": "not_performed_read_only",
        }
        if not signing_report["intercompany_ready"]:
            issue("signing.intercompany_unavailable", None,
                  "The configured INTERCOMPANY_SIGNING_KEY is missing, too short or an example placeholder. Preserve and configure the existing reviewed signing key; do not rotate it to repair pairing.")
        if not signing_report["transport_ready"]:
            issue("signing.transport_unavailable", None,
                  "Authenticated transport configuration is unavailable. Preserve the existing FEDERATION_SERVICE_KEY or the existing SECRET_KEY used to derive it.")

    return {
        "format": 1, "read_only": True, "reciprocal": reciprocal,
        "ready": reciprocal and not issues,
        "status": "verified" if reciprocal and not issues else "review_required",
        "instances": instances, "peers": peers, "databases": databases,
        # Keep these two keys for existing deployment report consumers.
        "healthcare_peer": peers.get("healthcare"), "life_peer": peers.get("life"),
        "signing": signing_report, "issues": issues,
        "next_step": (None if reciprocal and not issues else
                      "Run python -m tools.pairing status, then review python -m tools.pairing plan. Deployment checks never apply a pairing repair."),
    }
