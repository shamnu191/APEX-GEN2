# APEX GEN2 0156 — start here

## Use the complete application

1. Extract this ZIP into a fresh folder. The application root is `APEX_GEN2`.
2. Retain the existing root `.env` beside `run.py` and `RUN_APEX.bat`.
3. Run `SETUP_APEX.bat` to install the pinned application dependencies.
4. Run `RUN_APEX.bat --check` to validate the two database targets and their
   selected migration histories.
5. Run `RUN_APEX.bat`. Use the existing header switcher for Healthcare or Life.

The two source packages are independent components of one application. The root
entry point hosts both components with one login and the existing switcher.

## Permanent profile database arrangement

| Profile | Connection variable | Database |
| --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` |
| Sierra Life (Factory) | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` |

Each profile's modules share that profile's single authoritative PostgreSQL
database. Life does not use Healthcare as a fallback. Matching item codes or
numeric IDs do not join the two business databases. Healthcare Admin remains
the central administration surface; a Factory account does not become an Admin.

Keep the existing connection values, credentials, encryption keys, URL settings,
storage settings and database ownership identities. This update needs no new
database, cluster, business table or schema migration.

## Migration compatibility

All inherited local and cloud migration files are retained unchanged.

| History | Source head |
| --- | --- |
| Healthcare local or separately preserved cloud history | `20261107_0151_federation` |
| Independent Life history | `life_0009_central_scope` |

Preserve `HEALTHCARE_MIGRATION_PROFILE=cloud` for your existing DigitalOcean
Healthcare history. A local database using the original local history retains
`local`. The physical server location does not determine migration lineage.

A current 0155 database pair requires no migration for 0156. If the startup
check identifies an older or mismatched history, use the existing reviewed
preview/apply procedure for that history. This release does not stamp, reset,
merge or downgrade migration records.

## What to check in the UI

### Identity

The workspace selector, header, Module Hub and launcher use Sierra Healthcare or
Sierra Life. The personal greeting and profile area resolve the authenticated
person's name separately from the workspace name. Local Life actor IDs and
technical usernames are not rewritten.

### Export Excel

Existing Filtered/Full choice dialogs use one compact Aurora modal:

- **Filtered Data:** all authorized records matching the applied search and
  filters, across the matching result set.
- **Full Data:** all records allowed by the existing module export rules.
- **Cancel**, close and Escape dismiss the chooser.
- **Export Excel** uses the existing backend export.
- Keyboard focus remains in the open chooser and returns to its trigger.

Sales Orders uses this same dialog. Existing direct exports and template
downloads retain their existing behavior.

### Pagination

Existing paginated lists use a sliding window of up to ten page numbers with
First and Last. First goes to page 1; Last goes to the actual final page of the
authorized filtered result set. The current page remains highlighted.

On narrow screens or narrow containers, the numeric window becomes smaller and
the boundary controls use compact icons with First/Last accessible labels.
The controls remain on one horizontal row. Counts can appear above them.

Existing row limits remain. Sales Orders and both Invoice list families retain
their established ten-row pages. Existing filters, sorting and queue selection
rules remain in force.

## Existing workflows

The 0155 Review & Decide panel, canonical per-line coverage and original-requester
approval rules are retained. So are the 0154 Celiac, explicit stock selection,
replacement, draft, batch, PDF and booking workflows. Intercompany dispatch still
creates the Healthcare receiving workflow; Healthcare stock changes only through
valid Healthcare receiving.

## Evidence

The original uploaded **development archive** contains `IMPLEMENTATION_REPORT_0156.md`
and `tests156/VERIFIED_RESULTS_0156.json` describing the developer's recorded
checks and limitations. Those test/report files are intentionally omitted from
this clean DigitalOcean distribution. See `DIGITALOCEAN_UPDATE_0156.md` for
independently performed packaging checks and what remains untested. This ZIP
contains no actual credentials or test-database output.

The existing DigitalOcean configuration is included for continuity. No
deployment, GitHub push or production database change was performed.
