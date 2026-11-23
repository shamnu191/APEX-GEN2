# APEX GEN2 0197 — Local installation and reset administration

This is the complete application, continuing from **APEX_0196.zip**. It implements
the revised **Admin → Inventory & Operational Reset** request with two separate,
initially unselected modes. The retained Procurement, Sierra Life, Warehouse
stock-response, Celiac, delivery timing and comparison updates remain included.

## 1. Install the complete source locally

Extract into a new local directory and use the established APEX Python environment
and startup procedure. Preserve your installation's private configuration,
stable signing keys and separately stored uploads. The archive contains no real
credentials, backup files, database dumps, virtual environment or old ZIP archive.
`.env.example` is a reference, not a replacement for your configured settings.

| Workspace | Existing connection variable | Business database |
| --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` |
| Sierra Life | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` |

This feature adds no business database and no cross-database business writes.
The optional disposable backup-restore verification database is a local test
target only, never an ERP workspace. No reset runs during application startup,
migration, page opening, diagnostic inspection or report download.

## 2. Inspect source integrity and installed migrations

From the extracted `APEX_GEN2` root, run separately against the intended **local**
environment:

```text
python -m apex_runtime.migration_integrity
python tools/database.py healthcare status
python tools/database.py life status
```

The release verifies **456 migration files**, including the six new files across
the two supported Healthcare migration profiles. Expected current heads:

| History | Head |
| --- | --- |
| Healthcare local | `20261121_0197_inventory_reset` |
| Healthcare cloud profile | `20261121_0197_inventory_reset` |
| Independent Sierra Life | `life_0011_proposal_terms` — unchanged |

The new Healthcare revision follows `20261120_0195_drq_timing`. It creates reset
evidence tables, nullable source-closure references and constrained reset
movements/guards. **It does not clear stock or delete operational records.**
All earlier migration revisions, including the 0193 Alembic-width repair, remain
unchanged. The new revision is forward-only and refuses a Life workspace identity.

## 3. Preview and apply the Healthcare forward migration

Keep the migration profile (`local` or `cloud`) matching the installed history.
Do not combine folders, switch profiles to avoid an error, stamp unknown
revisions, downgrade, or reset a database. With your ordinary verified local
database backup, generate a fresh migration preview:

```text
python tools/database.py healthcare preview --file healthcare-0197-preview.json
```

Review the actual server, database, workspace marker, profile, current head,
pending revisions and schema findings. An installation current at 0195/0196 has
the new 0197 revision pending. An older installation may have earlier retained
revisions pending too. The preview must match the real installed schema.

Copy the actual `sha256` from that reviewed preview:

```text
python tools/database.py healthcare apply --file healthcare-0197-preview.json --confirm ACTUAL_REVIEWED_SHA256 --expected-database defaultdb
python tools/database.py healthcare verify
python tools/database.py life verify
```

`ACTUAL_REVIEWED_SHA256` is a placeholder. The expected database must be the
intended local target shown in the preview; use its actual name for a disposable
test environment. No Life migration is introduced. The `cloud` profile name
does not authorize remote deployment or a production migration.

Both profiles were tested on populated synthetic prior-0195 schemas. Your own
database and its installed migration state were not accessed or migrated.

## 4. Open the administrator module

Start APEX with `RUN_APEX.bat` or the established local command. Sign in as an
active central ERP administrator and select Sierra Healthcare. Open:

**Administration → Inventory & Operational Reset**

The two modes have different scope and confirmation phrases:

| Mode | Effect | Required phrase |
| --- | --- | --- |
| Inventory Only Reset | Zero current physical stock; retain historical receipts, stock movements, Sales Orders and other operational records. Active stock commitments block execution. | `RESET HEALTHCARE INVENTORY` |
| Complete Healthcare Operational Reset | Clear the reviewed Healthcare Inventory, Warehouse, Delivery Request, Operations, Sales Order and Delivery Schedule transaction graph, including its scoped history. Retain master data, users, Procurement, financial records, integration idempotency and permanent Admin audit. Protected external relationships block execution. | `RESET HEALTHCARE OPERATIONS` |

Neither mode is selected automatically. Choosing another mode invalidates the
previous diagnostic, backup selection and execution authorization.

## 5. Run the read-only diagnostic and inspect the impact

The page follows six stages: select scope, diagnostics, impact, backup,
administrator confirmation, execution and verification. Run the diagnostic and
review item-specific quantities, actual batches/locations, pending/unallocated
stock, blockers, affected modules, retained records and owned documents.

Download the Excel impact report for the exact snapshot. Screen tables are
paginated; the exported report includes all records in the diagnostic. Item and
NUPCO codes remain text, and quantities remain numeric. Merely inspecting or
downloading the report cannot perform a reset.

Resolve blockers through the existing authorized owning workflows, then run a
new diagnostic. The complete mode can remove Bookings/Holds when their whole
relationship graph is included. It cannot delete protected invoices or detach
Procurement receiving evidence. Still-receivable local Factory dispatches and
unresolved intercompany events also block the complete mode.

## 6. Obtain a genuinely verified backup

Follow **[docs/INVENTORY_RESET_BACKUP_0197.md](docs/INVENTORY_RESET_BACKUP_0197.md)**.
The verifier uses a full `pg_dump` from the same read-only database snapshot,
actually restores it into an explicitly confirmed empty loopback
`apex_restore_*` database, and compares identity, schema, all table contents,
database documents, large objects and sequences.

The private backup directory must be outside the application/source tree.
Supply the dedicated disposable restore target through server-side settings.
The console command does not create/drop databases and never performs a reset.

```text
python tools/inventory_reset_backup.py --mode INVENTORY_ONLY --admin-id YOUR_ACTUAL_ADMIN_ID --snapshot-digest YOUR_REVIEWED_64_CHARACTER_DIGEST --confirm-restore-database apex_restore_inventory_review
```

For the broader scope, select `COMPLETE_OPERATIONS` explicitly and use that
mode's digest and a fresh empty restore target. The password is requested
securely at the console. The resulting proof expires one hour after snapshot
start. A backup checkbox, file listing or unverified managed-backup identifier
cannot enable execution.

## 7. Deliberate execution and result

Return to the module, refresh diagnostic/backup status and select eligible
evidence. Review scope and reason, enter the exact confirmation phrase, and
reauthenticate with the current administrator password. The execution grant
lasts five minutes and is bound to the current session, administrator, database,
mode, snapshot, backup and operation UUID.

Only pressing the final destructive-action button submits the reset. The
backend rechecks every prerequisite under maintenance/table locks. If anything
changed, it rejects the stale request. If another reset is executing, it returns
a conflict. A database failure rolls back the operational transaction and leaves
a permanent failed-run record. Identical retries of a completed request return
the same run without duplicating movements or audit entries.

The result page shows completion only after authoritative zero-state verification.
Download its report and inspect Inventory Summary/Movement History as appropriate.
After Complete Operations, the scoped canonical lists and reports are empty;
the administrative reset record remains. After Inventory Only, historical
movements remain alongside the explicit reset adjustments.

There is no normal-screen Undo. Recovery requires an authorized full Healthcare
database restore, which also reverts later unrelated changes. The backup guide
explains that boundary and the separately reviewed role/privilege restoration.

## 8. Verification limits

See **[IMPLEMENTATION_REPORT_0197.md](IMPLEMENTATION_REPORT_0197.md)** and
**[tests/README_0197.md](tests/README_0197.md)** for executed results and commands.
All destructive tests used disposable loopback PostgreSQL databases with
synthetic records. No user's real database was read, reset or migrated.

Native browser layout/interaction, Windows backup ACL behavior, managed-provider
infrastructure and production-scale performance were not exercised here.
DOM/CSS tests do not establish native geometry. Review those items in a permitted
local environment before any separately authorized production use.

Local development only. No deployment, Git push or remote infrastructure change
was performed.
