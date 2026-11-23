# APEX GEN2 0195 — Local update and migration guide

This is the complete application continuing from **APEX_0194.zip**. The update
implements the revised Healthcare Warehouse response, Sales comparison,
Delivery Schedule and delivery timing requirements. Read
`IMPLEMENTATION_REPORT_0195.md` for the verified findings and test limits.

No deployment or update to your existing business databases was performed.

## 1. Install the complete source locally

Extract this ZIP into a new local directory. Keep your existing root `.env`,
stable signing keys and separately stored uploads with your installation
settings. `.env.example` is a reference, not a replacement for your configuration.
Activate your existing Python environment and install `requirements.txt` if
needed. This release adds no production dependency.

The application still uses two independent PostgreSQL business databases:

| Workspace | Configuration variable | Intended business database |
| --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` |

Use local endpoints for this update. Keep the Healthcare migration profile
(`local` or `cloud`) matching the installed history. Do not combine migration
folders from different releases or switch profiles to bypass an error.

## 2. Verify the source and current database identity

From the new `APEX_GEN2` root, run each command individually:

```text
python -m apex_runtime.migration_integrity
python tools/database.py healthcare status
python tools/database.py life status
```

Source integrity verifies **450 migration files**. Expected heads are:

| Migration history | Head in this package |
| --- | --- |
| Healthcare local | `20261120_0195_drq_timing` |
| Healthcare cloud profile | `20261120_0195_drq_timing` |
| Independent Sierra Life, unchanged | `life_0011_proposal_terms` |

Healthcare gains one forward revision, with identical local/cloud copies.
Its parent is `20261118_0192_warehouse_rejection`. The retained 0193 repair still
widens Alembic's revision field when needed before the earlier 33-character
Warehouse rejection revision is recorded. No historical revision is renamed.

## 3. Preview and apply the Healthcare migration locally

Keep a verified local backup. Generate a fresh preview against the intended
local Healthcare database:

```text
python tools/database.py healthcare preview --file healthcare-0195-preview.json
```

Inspect the server, database name, Healthcare identity, active profile, current
head, pending revisions and schema findings. An installation current at 0194
should have only `20261120_0195_drq_timing` pending. An older installation may
also have the retained earlier migrations pending; review those explicitly.

Copy the actual `sha256` from this preview. Apply only to the reviewed local
target, substituting that digest and the database name from the preview:

```text
python tools/database.py healthcare apply --file healthcare-0195-preview.json --confirm ACTUAL_REVIEWED_SHA256 --expected-database defaultdb
python tools/database.py healthcare verify
python tools/database.py life verify
```

`ACTUAL_REVIEWED_SHA256` is a placeholder. If your existing local Healthcare
database uses another name, use its actual reviewed name; do not rename or
repoint a database to satisfy an example. An already-current schema requires
verification, not another application of the migration.

The revision adds requested/confirmed date windows, confirmation actor/time,
reason and response revision snapshots. Existing unknown dates stay NULL;
stock, PO quantities, booking histories and identifiers are not rewritten.
No Life migration is needed for this update. If preview or apply reports a
schema/history problem, retain the specific error and resolve it; do not stamp,
reset, downgrade or use `--allow-remote` as a workaround.

Both Healthcare copies were applied to populated synthetic local schemas during
testing. This is not a rehearsal against a restored copy of your own database.

## 4. Start and use the updated workflow

Start with the existing `RUN_APEX.bat` or your established local launch procedure.
Authenticate normally and select Sierra Healthcare.

1. Create a PO, Celiac or Private/Cash Delivery Request. Explicitly choose
   **Single Date** or **Date Range**, enter valid timing and submit for the
   existing first-stage approval.
2. In Warehouse, open the approved request and Prepare Stock Response. Step 1
   selects the requested lines only; no batch or location is required there.
3. In Step 2, choose the permitted original/replacement item, actual available
   Warehouse/location/batch and explicit quantity. Click **Add to Response** in
   that item section. Add further batches or replacements as needed.
4. Added entries appear in the prepared comparison. Edit or remove a source
   without resetting other lines. Pending stock selections must be added or
   cleared before Review.
5. Explicitly **Confirm Requested Delivery Date** or **Change Delivery Date**.
   A changed date/window requires a reason. Legacy requests without recorded
   timing require an explicit proposed date/window rather than an invented
   confirmation.
6. Review the five-column comparison and expandable batches, then Send.
   Exact original items, full quantities and unchanged timing retain the
   established autoapproval behavior. Changed timing or other non-exact
   proposals require the original requester where the workflow requires it.
7. My Delivery Requests shows the same comparison and requested/proposed timing.
   Sales sees batch/MFG/EXP/quantity, without internal Warehouse locations.
8. Once validly finalized, Delivery Schedule shows one parent per DRQ and the
   Warehouse-confirmed date or range. Open its preview for all child details.

Add, Edit, Remove, draft saving and preflight do not move physical stock. Final
Send/approval retain the canonical hold, booking and transfer stages, including
the existing exact Private/Cash transfer behavior.

Drafts remain local browser/tab drafts scoped to workspace, user, DRQ and
response version. Version 4 separates added entries from pending picks and
retains delivery timing. Reopening revalidates current stock. Existing drafts
are converted without inventing confirmation or losing canonical source IDs.

## 5. Verification and remaining limits

Use `tests/README_0195.md` for the executed test matrix, commands and isolated
test setup. The included report distinguishes real PostgreSQL/HTTP checks,
actual-controller DOM checks and the unexecuted portable native-browser suite.

The supported browser environment denied local app access. Consequently, native
desktop/tablet/mobile geometry, visual alignment and browser-specific keyboard
behavior are not recorded as passed. No fake success or browser screenshot is
included. Execute the supplied 0195 browser suite and your authenticated local
walkthrough in an environment that permits browser access.

The global Aurora shell, launcher, no-sidebar navigation, complete Sierra Life
source and deployment configuration are retained. Older release guides are
historical; use this guide for 0195. Local development only; do not deploy.
