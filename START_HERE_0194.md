# APEX GEN2 0194 — Local update and migration guide

This is the complete application based on APEX_0193.zip, with a Healthcare-only
Warehouse Prepare Stock Response rework. Read `IMPLEMENTATION_REPORT_0194.md`
for the verified findings and limits. Nothing has been deployed or applied to
your existing databases.

## 1. Install the complete source locally

Extract the ZIP into a new directory. Keep the existing local root `.env`, stable
signing keys and separately stored uploads with your existing installation
settings. The supplied `.env.example` is a configuration reference, not a
replacement for your configuration. Activate your existing Python environment
and install `requirements.txt` if its dependencies are not already available.
This release adds no production dependency.

Use the existing two-database configuration:

| Workspace | Variable | Intended business database |
| --- | --- | --- |
| Healthcare | `DATABASE_URL` | `defaultdb` |
| Life | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` |

Use local PostgreSQL endpoints for this task. Keep the Healthcare migration
profile (`local` or `cloud`) that matches the already installed history. Extract
the complete source rather than mixing migration directories from different
releases. Existing local database names, if different from the intended business
names above, must be verified by the tool; do not rename or repoint a database
just to match an example.

## 2. Check source and existing database status

From the new `APEX_GEN2` root, run individually:

```text
python -m apex_runtime.migration_integrity
python tools/database.py healthcare status
python tools/database.py life status
```

There is **no new 0194 migration**. Expected current heads remain:

| Active migration history | Head |
| --- | --- |
| Healthcare local | `20261118_0192_warehouse_rejection` |
| Healthcare cloud profile | `20261118_0192_warehouse_rejection` |
| Independent Sierra Life | `life_0011_proposal_terms` |

The 0193 repair is retained unchanged: both Healthcare copies of the Warehouse
rejection migration widen `public.alembic_version.version_num` to 64 characters
when needed before recording the 33-character revision. No existing revision is
renamed. No new Life migration is required by 0194.

## 3. Preview only if an earlier Healthcare migration is pending

For a local installation still behind the retained Healthcare head, make a
verified local backup and use the existing review/apply tool:

```text
python tools/database.py healthcare preview --file healthcare-0194-preview.json
```

Inspect the actual server, database name, workspace identity, active profile,
pending revisions and schema findings. If the preview identifies an unexpected
schema/history problem, resolve that specific issue before applying. Copy the
actual `sha256` from this new preview. Only for the reviewed local Healthcare
target, use the exact digest and actual database name:

```text
python tools/database.py healthcare apply --file healthcare-0194-preview.json --confirm ACTUAL_REVIEWED_SHA256 --expected-database defaultdb
python tools/database.py healthcare verify
python tools/database.py life verify
```

`ACTUAL_REVIEWED_SHA256` is a placeholder. `defaultdb` must match the database
field in your actual local preview; substitute the reviewed local name if
different. An already-current Healthcare schema needs no apply operation.
Do not apply a Life migration for this update. Do not stamp, reset, downgrade,
switch histories or use `--allow-remote` to bypass an error.

No database migration was applied to your system during preparation of this
ZIP. The local test databases used only synthetic fixtures. The 0193 repair was
rechecked through its six retained regression checks and migration integrity;
that is not a rehearsal against a restored copy of your own database.

## 4. Start and check the workflow

Use the existing `RUN_APEX.bat` or existing local launch procedure from this
application root. The existing launch/deployment files are unchanged. Open the
local application, authenticate normally and select Sierra Healthcare.

1. Open an approved Delivery Request with Replacement Allowed = YES.
2. Choose Prepare Stock Response. Step 1 contains the requested lines only.
3. Select lines and Continue to Stock Selection. A batch/location is not a
   prerequisite for leaving Step 1.
4. Prepare each selected item in its own full-width section. Choose the allowed
   fulfillment mode, actual Warehouse/Location/batch and explicit quantities.
5. Add additional batches or replacement Items as needed. A selected batch starts
   with a blank quantity; no maximum stock quantity is silently selected.
6. Review all lines and the approval explanation, then Send Warehouse Response.
   Exact original coverage uses the established automatic approval. Changed
   proposals continue to the original requester.

Drafts remain browser/tab drafts scoped to workspace, user, request and response
version. Save Draft preserves per-line selections; Resume revalidates live
stock. Drafts do not reserve physical stock. A disabled browser storage policy
is reported instead of preventing the stock workflow from opening.

Selection and preflight do not move stock. On final Send and later approval,
the existing canonical holds, booking and transfer behavior remains: ordinary
PO exact approval creates its established booking, while the existing exact
Private/Cash flow may execute its transfer at that stage. This release does not
introduce a new movement stage.

## 5. Verification status

The final local verification passed 130 combined Python tests, a separate four
case missing/invalid CSRF test, and 35 actual-controller DOM tests. It includes
real PostgreSQL persistence, rollback/concurrency and a controller-to-real-HTTP
replacement flow. See `tests/README_0194.md` for commands and isolated test setup.

The supported browser environment denied access to the local app. Consequently,
desktop/tablet/mobile geometry, native dropdown keyboard interaction and visual
alignment are **not recorded as passed**. The portable native-browser suite is
included for local execution; it is not a completed test result.

This guide authorizes no deployment. The package preserves the existing
DigitalOcean-compatible configuration, but no cloud service was contacted or
changed for deployment.
