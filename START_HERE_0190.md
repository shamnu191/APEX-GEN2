# APEX GEN2 0190 — Local update and migration guide

This is the complete application implementing all three requested features,
continued from the complete APEX 0189 build. Read `IMPLEMENTATION_REPORT_0190.md`
and `docs/verification_0190/Factory_HTTP_Investigation.md` for evidence and limits.

## 1. Prepare a separate local installation

Extract into a new folder and work from its `APEX_GEN2` root. Retain the old
installation and verified backups. Use private local development configuration
and the appropriate existing non-production signing/federation keys. Keep
private `.env` files, keys, business uploads and backups out of shared ZIPs.

| Workspace | Environment variable | Requested database |
| --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` |

Point both distinct URLs at your intended **local** PostgreSQL instance. Do not
use production URLs or `--allow-remote`. If a restored local copy has a different
name, use that actual reviewed name below. This release does not rename or merge
databases or create a third business database.

Preserve `HEALTHCARE_MIGRATION_PROFILE` according to the installed history.
The retained `local` and `cloud` histories differ; both contain identical 0190
changes. Do not change profiles to evade a history/integrity failure. Existing
DigitalOcean-compatible configuration is retained; no deployment is included.

The existing Windows setup and read-only update check remain available:

```bat
SETUP_APEX.bat
APEX_UPDATE.bat --check-only
```

Or install the existing root runtime requirements in your local environment:

```bash
python -m pip install -r requirements.txt
```

## 2. Check each target

Stop competing local application/worker processes while applying migrations.
Verify local backups through the installation's established process. From the
application root:

```bash
python -m apex_runtime.migration_integrity
python tools/database.py healthcare check
python tools/database.py life check
```

| Workspace | Previous 0189 head | New 0190 head |
| --- | --- | --- |
| Healthcare | `20261118_0189_celiac_boxes` | `20261118_0190_factory_terms` |
| Life | `life_0009_central_scope` | `life_0011_proposal_terms` |

An 0189 installation normally has two pending revisions per active workspace.
Pending migrations before apply are expected. Missing historical columns,
unexpected ownership or other incompatibilities require investigation first.

## 3. Preview both migrations independently

```bash
python tools/database.py healthcare preview --file healthcare-0190-review.json
python tools/database.py life preview --file life-0190-review.json
```

Inspect the actual server/database name, workspace identity, migration profile,
current/pending revisions, schema findings and `sha256` digest in each file.
A review for one workspace cannot authorize the other. These are live read-only
target inspections; Life migrations require verified ownership.

| Revision | Target | Forward change |
| --- | --- | --- |
| `20261118_0190_po_numbering` | Healthcare | Nullable numbering mode, unique creation request key and payload fingerprint on canonical POs |
| `20261118_0190_factory_terms` | Healthcare | Nullable proposal classification and date/conditions check-constraint support |
| `life_0010_factory_departments` | Life | Product routing, line-department snapshots and explicit team grants |
| `life_0011_proposal_terms` | Life | Matching proposal classification and date/conditions support |

No migration renumbers POs, changes historical primary keys, resets counters,
rewrites decisions or assigns guessed departments/numbering modes. Historical
proposal classifications remain NULL. Life numbering reuses its existing
counter and customer mapping; no second number column or sequence is created.

## 4. Apply the exact reviewed previews locally

Replace each digest placeholder with that preview's `sha256` value. The database
argument must equal the actual local database name shown in the preview.

```bash
python tools/database.py healthcare apply --file healthcare-0190-review.json --confirm HEALTHCARE_PREVIEW_SHA256 --expected-database defaultdb
python tools/database.py life apply --file life-0190-review.json --confirm LIFE_PREVIEW_SHA256 --expected-database apex_sierra_life
```

The shipped tool verifies the digest, current source/schema/identity, database
name, ownership and migration lock. If the source or target changes, create and
inspect a fresh preview using a new filename; the tool does not overwrite an
existing review file. Never resolve rejection by stamping, resetting or
downgrading a business database.

```bash
python tools/database.py healthcare verify
python tools/database.py life verify
```

Both must report the correct workspace identity and `schema_ready: true`.
Restart locally using the existing launcher after both succeed. Preserve paired
instance identities and signing keys. Do not create another pairing or repeat
historical Factory transition just to apply this update. Restarting loads the
application's content-derived asset revision.

## 5. Configure departments explicitly

The baseline has per-line responses but lacks department ownership configuration.
This release supplies that scope over the existing confirmation ledger.

In **Sierra Life → Factory → Order Request → Department Routing**:

1. An authorized Factory Administrator assigns each relevant product to Bakery,
   Liquid Formula or Powder and records a reason.
2. Grant departments to active Factory users. Their existing centralized Life
   entitlement, Factory edit permission and supplier/customer scope still apply.
3. On an existing order, use **Apply configured departments** to fill unassigned
   lines. New incoming lines automatically use existing product mappings.

Mapping changes affect future assignments; existing line ownership and decisions
are preserved. Revoked grants do not fall back to broad access. Administrators
can perform parent Accept before routing, but everyone must route a line before
submitting its quantity response. Parent Accept never confirms all lines.

## 6. Check the local workflows

A new Healthcare PO's final review starts with both numbering radios empty.
Manual preserves the exact valid unused value; Automatic assigns the next
available official `PO-######`. Success shows the actual saved number. Retry an
interrupted submission from the same draft to retain its idempotency key.

Formally place a PO for a Supplier Master name containing `sierra` in any letter
case. Existing signed integration sends the professional issued PDF to Life.
Non-Sierra orders retain email preparation/sending. Do not send real supplier
email merely as a smoke test.

Life displays its independent `PO-######` and the original Customer PO Reference.
Accept the parent for review, then let authorized departments respond. Changed
quantity, known date or conditions remain proposals until the original
authorized Healthcare requester decides them. A pending synchronization message
means the local decision/event is durable, not that the remote update succeeded.

The existing worker/retry tool is unchanged:

```bash
python tools/deliver_intercompany.py healthcare --limit 50
python tools/deliver_intercompany.py life --limit 50
```

Use only the same locally paired installation. Never alter stored event IDs,
signatures or revisions, or write directly to the other business database to
force delivery.

Automated tests use synthetic `apex_test_*` databases and reset those test
schemas. **Never run them against `defaultdb`, `apex_sierra_life`, a business
installation or a restored business copy.** See `tests/README_0190.md`.
