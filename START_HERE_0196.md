# APEX GEN2 0196 — Local update guide

This complete application continues from **APEX_0195.zip**. The new change is
limited to Healthcare Delivery Request comparison presentation. It adds no
database revision, production dependency or application build step.

## 1. Install the complete source locally

Extract into a new local directory. Use your existing Python environment and
established local startup procedure. Keep your installation's `.env`, stable
signing keys and separately stored uploads with your configuration; the package
excludes real credentials and signing keys. `.env.example` is a reference,
not a replacement for your settings.

| Workspace | Variable | Intended business database |
| --- | --- | --- |
| Healthcare | `DATABASE_URL` | `defaultdb` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` |

Use local endpoints. There is no new business database, cross-database write,
workspace fallback or change to authentication/session routing.

## 2. Check the source and installed schema

From the extracted `APEX_GEN2` root, run separately:

```text
python -m apex_runtime.migration_integrity
python tools/database.py healthcare status
python tools/database.py life status
```

Source integrity verifies **450 migration files**. Expected heads are unchanged:

| History | Head |
| --- | --- |
| Healthcare local | `20261120_0195_drq_timing` |
| Healthcare cloud profile | `20261120_0195_drq_timing` |
| Independent Sierra Life | `life_0011_proposal_terms` |

If your local installation is current at 0195, **there is no 0196 migration to
apply**. Continue with normal local startup. Asset versions were updated so the
changed comparison JavaScript and CSS are requested freshly.

## 3. Only if the local Healthcare schema is older

Keep the migration profile (`local` or `cloud`) matching your installed history.
Do not combine migration folders or switch profiles to bypass an error. With a
verified local backup, generate a fresh preview:

```text
python tools/database.py healthcare preview --file healthcare-0196-preview.json
```

Review the server, database name, workspace, active profile, current head,
pending revisions and schema findings. An 0194 schema should have the retained
0195 timing revision pending; earlier schemas may have other retained revisions.

Copy the actual `sha256` from the reviewed preview and use the existing apply
workflow for that local target:

```text
python tools/database.py healthcare apply --file healthcare-0196-preview.json --confirm ACTUAL_REVIEWED_SHA256 --expected-database defaultdb
python tools/database.py healthcare verify
python tools/database.py life verify
```

`ACTUAL_REVIEWED_SHA256` is a placeholder. The expected database must match the
intended local target shown in the preview. Do not rename or repoint a database
to satisfy an example.

The retained 0193 repair accommodates long Alembic revision identifiers; no
historical revision was renamed. The retained 0195 migration keeps unknown
historical dates NULL. There is no new Life migration. Do not reset, stamp,
downgrade or use a remote override to hide an error. Test migrations were run
on populated synthetic schemas, not on a restored copy of your own database.

## 4. Updated comparison behavior

Start using `RUN_APEX.bat` or your established local process, sign in normally
and select Sierra Healthcare.

1. In **My Delivery Requests**, select a request. The compact queue and header
   summary remain in place. The preview uses the new five-column comparison.
2. Open **View Request**. Names/codes appear together, for example
   **Gluten Free White Toast - GF500**, with metadata above the comparison.
3. In Warehouse **Prepare Stock Response**, continue the existing selection
   workflow and use **Add to Response**. Added entries use the same comparison.
   Preparation controls and quantity rules are unchanged.
4. One original with several proposals has merged requested-side cells.
   Group Replace has independent lists retaining the actual group relationship.
5. Expand **View Batches (N)** for all selected batches, dates and quantities.
   Warehouse retains authorized internal locations; Sales output omits them.
6. Continue through existing timing confirmation, **Review & Send** and
   requester decisions. Draft preview uses the new presentation; Continue Draft
   still restores and revalidates the existing canonical stock plan.

Batch disclosure makes no approval/stock request and does not reload the page.
Existing selection, approval, booking and movement stages remain authoritative.

## 5. Verification and local visual review

See `tests/README_0196.md`. Final automated results are 238 Python/HTTP/PostgreSQL
and 84 DOM/CSS checks passed. Six opt-in native browser cases are included for
390/1024/1826-pixel layouts, rowspans, groups and batch privacy/disclosure.
They were not executed because the supported browser environment denied access.

Run those cases in a permitted local environment and check the authenticated
requester/Warehouse views with representative long names and multiple batches.
Native geometry, touch and keyboard behavior remain unverified here. No visual
pass is claimed. No deployment or business-database update was performed.
