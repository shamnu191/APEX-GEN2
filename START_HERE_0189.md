# APEX GEN2 0189 — Local update guide

This is the complete application built from the supplied APEX 0188 ZIP.
Read `IMPLEMENTATION_REPORT_0189.md` for the implementation and actual test
coverage. The update requires **one new Healthcare migration**. There is no
new Life migration or Life business-schema change.

## 1. Extract and retain the installation configuration

Extract the ZIP into a new folder and work from its `APEX_GEN2` root. Retain
the existing installation and verified database backups. Copy your existing
root `.env` and preserve its signing/federation keys and separately stored
uploads. Do not copy secrets into a shared release ZIP.

Use the existing two distinct local PostgreSQL targets:

| Workspace | Configuration | Requested business database |
| --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` |

Use restored local copies for the first installation check. If those copies
have different names, the **actual independently verified local target name**
must appear in the preview and apply command. This update does not rename or
create a third business database. Keep the Healthcare migration profile that
matches the installed history; the retained `local` and `cloud` histories are
different. Both contain the same new 0189 change. Do not switch profiles to
avoid an integrity failure.

From Windows, use the existing dependency setup and read-only checks:

```bat
SETUP_APEX.bat
APEX_UPDATE.bat --check-only
```

The expected heads for this source are:

```text
Healthcare: 20261118_0189_celiac_boxes
Life:       life_0009_central_scope
```

An existing Healthcare 0188 database will normally report the previous head
`20261115_0187_exclusion_lines` and one pending migration. A check reporting a
pending migration before apply is expected. Other missing columns, ownership
conflicts or unexpected revision histories require investigation before apply.

## 2. Preview the Healthcare migration

Use the application's existing reviewed migration tool:

```bat
".venv\Scripts\python.exe" tools\database.py healthcare preview --file healthcare-0189-review.json
".venv\Scripts\python.exe" tools\database.py life check
```

Review the generated JSON's workspace, server, actual database name, identity,
migration profile, pending revisions and schema findings. Verify the server is
your intended local PostgreSQL instance. Keep the exact SHA-256 returned by
this preview. The preview is specific to this source and that database state;
the tool rejects a stale or edited review. Use a new filename for a new preview.

The new migration creates the Healthcare Celiac denomination table and adds
Box Size and applied denomination snapshots to Delivery Requests. It preserves
legacy requests with unknown box choices; it does not seed guessed values or
backfill an invented box. New Celiac requests require an explicit box choice.

## 3. Apply locally after reviewing and verifying backups

The existing Windows updater can perform its established backup, confirmation,
migration and verification sequence:

```bat
APEX_UPDATE.bat
```

Alternatively, after taking and verifying backups and stopping competing local
ERP processes, use the explicit Healthcare apply command. This explicit command
does **not** create a backup itself:

```bat
".venv\Scripts\python.exe" tools\database.py healthcare apply --file healthcare-0189-review.json --confirm ACTUAL_SHA256_FROM_THIS_PREVIEW --expected-database ACTUAL_REVIEWED_LOCAL_DATABASE_NAME
".venv\Scripts\python.exe" tools\database.py healthcare verify
".venv\Scripts\python.exe" tools\database.py life check
RUN_APEX.bat --check
```

Replace both uppercase placeholders with the actual reviewed values. For the
specified Healthcare local database, `--expected-database` is `defaultdb`.
Do not use a copied hash, guessed name, remote-apply flag, stamp, reset or
downgrade. The migration is forward-only. A current Life database requires no
schema apply for this release. Older installations may have earlier pending
migrations; the preview lists those explicitly.

On Linux/macOS, the equivalent commands use `python tools/database.py ...`
inside your existing application virtual environment. Start through the
existing single-application entry point after the checks succeed.

## 4. Configure real denomination values

Open **Sierra Healthcare → Master Data → Item Celiac Denomination**. Assign its
View/Edit permission through existing user permissions as appropriate. There
are exactly two cards: **Big Box** and **Small Box**.

Each master discovers canonical items from all Celiac Sales POs, including
zero-stock items. Enter the approved per-meal quantities and choose **Save
Changes**. Save before navigating to another master-data page. Values are
independent between boxes. Empty values mean not configured; an explicit zero
requires **Not Required (zero)**. The supplied ERP uses whole-piece stock
quantities, so this release supports whole `PCS` and rejects fractional or
unsupported UOM conversions.

No business denomination values have been prefilled. The examples in the
tests are synthetic and are not part of the application data.

## 5. Verify the local workflow

Create a new Celiac request and confirm both Box Size radios start unchecked.
Choose a box, an authorized area, hospital, Number of Meals and Replacement
Allowed. Complete the existing first approval. Warehouse selects an eligible
Celiac PO and sees every applicable line with read-only calculated Requested
Quantity. Missing denominations and requested quantities above canonical
Remaining Eligible Quantity stay visible and block continuation.

Open Prepare Stock Response. All requested items remain together, including
zero stock and shortages. Expand **Prepare Stock** beside each line, choose
original batches or permitted replacements, save/resume a draft, and use the
single **Review & Send** action for the whole request. Confirm the final
summary/PDF includes the saved box and applied denomination, and that the
original requester receives the existing approval decision when required.

Legacy Celiac requests without a saved box are readable but cannot start a new
calculated response. Use the existing requester/approval edit path if still
pending or returned. For an already approved legacy request, cancel and create
a new request with an explicit choice. A response already sent keeps its
recorded denomination snapshot during requester decisions and Warehouse
revisions; later master edits do not rewrite that response's original request.

Also check ordinary PO Delivery and Private/Cash in the same continuous editor,
and an existing Qty-heading Excel import in each applicable workspace. Use
`tests/README_0189.md` for automated test commands and their environment needs.

No deployment is part of this release task. The package retains the existing
deployment files unchanged; this guide is for local installation only.
