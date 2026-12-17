# APEX GEN2 0339 · DigitalOcean App Platform

**Upgrading a fully deployed 0337 or 0338 release.** The loading and icon update adds no tables, migrations, secrets or service settings. Confirm that the paired databases already have the release heads listed in stage 2. Keep the reviewed 0337 service policy, release job, settings and bindings. Back up both databases and roll out the 0339 code with the existing release gates. Verify both health paths, the `0339-release` readiness header, session continuity and a first module open in both workspaces. Save open work and refresh the browser once to pick up the new tab host. Check the icon in a normal Chrome and Edge window at login, Home and inside each workspace. Check a fresh module opening, an already loaded tab and a manual reload. Static assets have content-based version URLs. No cache clearing is needed. The prior 0337 or 0338 release can serve the same schemas if rollback is needed. Keep the migration guard value tied to the 0337 schema change.

**Starting on 0336 or its original database heads.** Follow the two stages below. For an incomplete upgrade, retain the verified compatible deployment and follow the recovery instructions before proceeding.

**Deploy the same commit twice when upgrading from 0336.** Install the compatibility stage on the unchanged databases first. A strict 0336 worker rejects both the new schema and an intermediate schema as its cached check expires. Changing the new container alone cannot protect that worker. Leave both databases online. Never stamp, downgrade, unpair, reset or recreate either database.

The shipped `deploy/app.yaml` is the maintained service and PRE_DEPLOY policy. The merger consumes it and the exported live spec together. Do not replace the existing app with the policy file. Copying a file into Git does not update the live spec. The package contains no live credentials or live capacity assumptions. The actual region, origin, repository, branch, triggers, component names, private settings, domain, routes, databases and upgraded capacity stay in your exported spec.

## Prerequisites

1. Use a maintenance-controlled release from the current production source. Reserve the branch for the entire two-stage rollout. Record the current healthy deployment ID and commit and export its exact spec. Take coordinated backups with point-in-time recovery of both databases and rehearse on an isolated restored pair. Isolate email and external integrations there. Require direct PostgreSQL connections or session pooling with persistent LISTEN support, TLS and independent database names. Transaction pooling loses listener affinity.
2. Keep the existing names, database UUIDs, reciprocal peer rows and verified Life factory transition. The approved starting heads are Healthcare cloud `20261215_0330_sync` and Life `life_0048_qa_0334`. Keep `DATABASE_URL`, `SIERRA_LIFE_DATABASE_URL`, `HEALTHCARE_EXPECTED_DATABASE`, `LIFE_EXPECTED_DATABASE`, `APP_BASE_URL`, `SECRET_KEY`, `INTERCOMPANY_SIGNING_KEY`, any existing Life, federation, OAuth, object storage and encryption keys accessible to the correct components. Keep key material identical across versions. Keep `APEX_TRUST_PROXY=true` behind one trusted ingress, the same HTTPS origin, secure cookies, `INTERCOMPANY_AUTODELIVER=true` and existing authentication settings. Preserve workspaces' separate cookie names, path and signing configuration. Never export secrets into this repository.
3. Check overlap capacity. Per database, allow at least (old plus candidate web instances) × workers per instance × (pool size + overflow + two dedicated autocommit listeners). Add coordinator, per-database migration lock, Alembic and reconciliation connections, normal operational clients and a reserve. With two overlapping instances of one worker, pool 2 and overflow 1, reserve ten web/listener connections per database plus at least four job connections and operational headroom. Verify the actual configured limits, direct connections, memory and ingress capacity. Keep long downloads and uploads inside the measured drain budget. Check event-stream flushing without buffering and observe comment heartbeats approximately every 15 seconds. A proxy may reconnect streams, which recover current counts.
4. Use Python 3.12 with the root requirements and a current authenticated doctl. Check out the reviewed source at repository root for both components. The commands below run from that root in a POSIX shell. Assign APP_ID, WEB and JOB to the existing app ID, web component name and PRE_DEPLOY component name. PRIVATE must be a protected directory outside the project. Supply ORIGIN as the existing HTTPS origin. Keep spec exports, comparisons, shell history and CLI output private. Use fresh filenames on each run.

```sh
umask 077
mkdir -p "$PRIVATE"
doctl apps spec get "$APP_ID" > "$PRIVATE/live.yaml"
python -m deploy.app_spec check
python -m deploy.app_spec merge --live "$PRIVATE/live.yaml" --service "$WEB" --job "$JOB" --stage bridge --output "$PRIVATE/bridge.yaml"
doctl apps spec validate "$PRIVATE/bridge.yaml" >/dev/null
```

If a spec lacks a required runtime binding or uses redacted values, restore the existing encrypted or managed bindings in App Platform and export again. Do not paste secrets into commands or invent missing values. Review the private diff including HTTP port, source directory and Dockerfile path. Resolve customized monorepo layout, ingress protocol or conflicting PORT settings before deploying. Confirm both components resolve the identical reviewed commit. The merge keeps the existing source trigger. When deploy-on-push is active, temporarily put automatic rollouts on hold in App Platform before publishing the commit. Export the original trigger first. Use the reviewed merged spec to restore the original trigger as part of the controlled deployment, with no unrelated changes on the branch. Never let the old job execute a forward upgrade before the bridge.

## Stage 1 · Compatibility on unchanged schemas

Publish the reviewed commit and apply the bridge spec together. This is a read-only job with `python -m deploy.predeploy_gate --check --require-pairing`. Both components have `APEX_ROLLOUT_STAGE=bridge` and `APEX_AUTO_MIGRATE=false`. Stock Adjustment is closed in this stage. Existing adjustments, ledger calculations, events, permissions and history remain intact. Normal operations and direct stock-removal protection stay active.

```sh
doctl apps update "$APP_ID" --spec "$PRIVATE/bridge.yaml" --update-sources --wait
curl -fsS -D - "$ORIGIN/readyz"
curl -fsS "$ORIGIN/healthz"
```

Require the `X-APEX-Rollout` header to report `0339-bridge`. Confirm in App Platform that both components used the intended commit, the deployment is ACTIVE, every old web instance and worker has drained, no strict 0336 instance remains and both databases are at the original heads. Do not infer drain completion from a single healthy probe. Record this bridge deployment and immutable commit as the rollback target. Verify the same authenticated sessions still open both workspaces, pinned tabs and prior revision assets. Check bell updates, grant filtering and signed acknowledgements. Stop here on failure.

## Stage 2 · Forward migration and cutover

Export the active bridge again. Verify the branch is unchanged. Supply `--bridge-drained` only after completing stage 1. That flag records the operator's verification in the job. Both stages use the same application files.

```sh
doctl apps spec get "$APP_ID" > "$PRIVATE/active-bridge.yaml"
python -m deploy.app_spec merge --live "$PRIVATE/active-bridge.yaml" --service "$WEB" --job "$JOB" --stage release --bridge-drained --output "$PRIVATE/release.yaml"
doctl apps spec validate "$PRIVATE/release.yaml" >/dev/null
doctl apps update "$APP_ID" --spec "$PRIVATE/release.yaml" --wait
curl -fsS -D - "$ORIGIN/readyz"
curl -fsS "$ORIGIN/healthz"
```

The release job alone enables `APEX_AUTO_MIGRATE=true` and runs `python -m deploy.predeploy_gate --migrate --require-pairing`. Production forward execution requires the explicit release stage and the bridge-drained control. The coordinator holds a session advisory lock on each database, validates both targets, reviews their exact current schemas, then invokes independent reviewed Alembic upgrades with bounded lock waits. The new tables and their indexes are created empty. Existing ledger functions retain their signatures. Signal triggers apply to both writers. No bulk alteration of existing stock or history is needed. A second migration run must stop until the coordinator releases both locks. Status, pairing, capabilities and resumable notification reconciliation are checked before success. New heads are Healthcare `20261217_0337_adjust` and Life `life_0049_adjust`.

Both stages run `gunicorn --config gunicorn.conf.py run:asgi` on port 8080. The web process always uses a read-only paired check. Keep normal web threads in GUNICORN_THREADS, separate probe capacity, no preloading and a 135-second graceful timeout. App Platform readiness checks /readyz after 25 seconds every 10 seconds with a 4-second deadline and six failures allowed. Process liveness uses /healthz after 120 seconds every 20 seconds with a 5-second deadline and five failures allowed. The platform starts routing only to a ready replacement and drains ingress for 60 seconds before SIGTERM. Its 180-second termination grace leaves cleanup time after the Gunicorn deadline. On SIGTERM listeners wake, new claims stop, active work is drained and pending database work remains retryable. Keep the independent five-minute intercompany fallback. Retain platform rolling deployment and sufficient overlapping capacity. Do not manually terminate the healthy service.

Require `0339-release`, two healthy workspace logins with the prior cookies, successful CSRF-protected saves, a working event stream, a controlled receipt/adjustment rehearsal on the restored pair, exactly one acknowledged signed message per event, clean worker exits, and no unexpected HTTP errors in access or platform logs. Check real request percentiles against the drain settings before accepting production. Revalidate the private diff and confirm the original capacity, database attachments and deployment triggers remain unchanged.

## Failure and rollback

- A failed build, gate, startup or readiness check must receive no user routing. Leave the existing ACTIVE deployment serving. Inspect component logs, both schema reports and the failing prerequisite. Run `python -m deploy.predeploy_gate --audit --require-pairing` with the verified runtime environment. Use the bridge stage for overlap checks. Resolve the cause before retrying. Do not drop database objects to get a green gate.
- A partial upgrade leaves one database at its new head. Keep the bridge running. Reapply the approved release job on the same reviewed source after resolving the lock, validation or connection problem. The coordinator skips the already-current head and verifies both. A failed reconciliation resumes from committed checkpoints. Do not resend events, replay invoices or enter stock again.
- Before any change to either database the prior strict deployment is a possible rollback. **After either change, roll back only to the recorded bridge deployment or another explicitly verified compatible build.** Use App Platform deployment history to restore that known healthy bridge commit and spec, including the read-only job. Verify no branch drift, health, both schemas, existing sessions, balances and outbox/inbox acknowledgements. Adjustments are unavailable during bridge rollback. Preserve all approvals and historical movements for the forward retry. If the bridge itself has a defect, deploy a corrected compatible version with the read-only gate. Do not restore the strict 0336 process against advanced schemas. Destructive changes require a later reviewed release after the rollback window.
- Do not rotate session, signing or encryption keys, clear cookies, change domain, reset identity tables or remove CSRF or revocation checks to recover. Normal account expiry and permission revocation still apply.

## Maintained release checks

Run `python -m deploy.package ../APEX_0339_Navigation_Loading_and_Icon_MDOR_Complete.zip` from a clean source tree. The output must be a fresh path. The package command checks both migration profiles from the extracted archive, all required policy files and doctl schema validation. Docker repeats the offline source gate. Update the maintained spec, review its digest, re-extract the official schema and run doctl validation for future MDOR builds. Preserve the same paired deployment sequence whenever a new head is introduced.

Schema sources are the [DigitalOcean App Spec reference](https://docs.digitalocean.com/products/app-platform/reference/app-spec/), [termination settings](https://docs.digitalocean.com/products/app-platform/how-to/configure-termination/), [public OpenAPI contract](https://api-engineering.nyc3.cdn.digitaloceanspaces.com/spec-ci/DigitalOcean-public.v2.yaml) and [Gunicorn ASGI worker](https://gunicorn.org/asgi/). The packaged contract contains the App Spec validation subset with its source digest. Review [the local evidence and limits](docs/RELEASE_0337.md) before rollout.
