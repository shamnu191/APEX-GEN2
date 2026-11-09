> DigitalOcean package note: use DIGITALOCEAN_DEPLOY.md for deployment and migration-profile selection. This retained feature/local guide predates the cloud packaging changes. Verification reports and test fixtures are intentionally not included in the distribution.

# APEX GEN2 0154 — local setup and Delivery Request update

## Use the complete application

1. Extract this ZIP into a fresh folder. The top-level folder is `APEX_GEN2`.
2. Keep your existing configuration in **one `.env` beside the root `RUN_APEX.bat` and `run.py`**.
3. Run `SETUP_APEX.bat` to install the application's pinned dependencies in its local virtual environment.
4. Run `RUN_APEX.bat --check` to check both configured database identities and migration heads.
5. Run `RUN_APEX.bat` and use the existing header workspace switcher.

The two source directories are parts of one application. Do not start each as a separate server.

## Database configuration

| Workspace | Environment variable | Requested database name |
| --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` |
| Sierra Life (Factory) | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` |

The example file uses loopback PostgreSQL and placeholder credentials. Retain
your real existing configuration and database identities. A local test/development
installation may use its own independent database names. Life never falls back
to `DATABASE_URL`. The workspace is fixed by the application component, with
Healthcare at the root and Life under `/life`.

## Existing schemas and data

0154 adds **no migration**. All migration files and their original checksum
manifest are preserved. An already-current 0153 pair requires no schema change
for these corrections. The expected heads remain:

- Healthcare: `20261107_0151_federation`
- Life: `life_0009_central_scope`

If a check reports an older/incompatible schema, follow the existing reviewed
database procedure in `START_HERE_0153.md`. Do not stamp, downgrade or reset a
database to bypass the check. Existing Factory transition safeguards remain active.

## Delivery Request behavior

Every relevant page displays **Sierra Healthcare** or **Sierra Life (Factory)**.
Generated request links and notifications carry their originating workspace.
Opening an authorized link for the other workspace navigates to its owning
application; a transaction submitted with a conflicting workspace is rejected.

Celiac POs open the dedicated Celiac intake. Area, Hospital Name, Number of Meals
and Replacement Allowed are required. Item lines are optional; Warehouse resolves
the eligible PO and lines before preparing stock.

New normal, Celiac and Private/Cash forms require an explicit compact Yes/No
replacement choice. Existing saved choices remain intact. New single-item
replacement responses have an immediately enabled Qty to Satisfy and blank
Original/Replacement radios; no stock or batches are precommitted.

Warehouse drafts remain the existing browser-tab draft mechanism, scoped by
workspace, user, request and response revision. **View Draft** inspects saved
choices; **Continue Draft** explicitly restores them. Draft stock is revalidated
before submission. A browser draft is not a server stock reservation and does not
follow the user to another computer. Server-saved response revisions remain
available through their existing authenticated workflow.

Selecting **Unable to Deliver** clears that line's conflicting unsent choices.
A collective basket touching that line must be rebuilt for any remaining group
members because its physical stock cannot be split by an invented conversion
ratio. Other independent item drafts stay intact. Finalized history remains intact.
An all-unable response completes without requester acceptance. A mixed or non-exact
supply proposal keeps the original requester's decision step. Exact original
item/quantity matches with eligible batches retain automatic approval.

## Deployment files

The root DigitalOcean-compatible deployment configuration is included. This task
does not deploy the application. Keep deployment-specific connection URLs,
secrets, OAuth settings and storage settings outside the ZIP.

## Verification

See `IMPLEMENTATION_REPORT_0154.md` for the actual local database, browser and
regression results. Test source lives in `tests154/` and the retained `tests153/`
regression suite. Tests must use disposable local PostgreSQL databases; never
run the fixture or verification scripts against existing business data.
