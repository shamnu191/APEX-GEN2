> DigitalOcean package note: use DIGITALOCEAN_DEPLOY.md for deployment and migration-profile selection. This retained feature/local guide predates the cloud packaging changes. Verification reports and test fixtures are intentionally not included in the distribution.

# APEX GEN2 0155 — local setup and response approval

## Start the complete application

1. Extract the ZIP into a fresh folder. Its top-level folder is `APEX_GEN2`.
2. Retain your existing `.env` beside the root `RUN_APEX.bat` and `run.py`.
3. Run `SETUP_APEX.bat` to install the application's pinned dependencies.
4. Run `RUN_APEX.bat --check` to verify both database identities and migration heads.
5. Run `RUN_APEX.bat` and choose the workspace using the existing header switcher.

The Healthcare and Life source trees are components of one application. Do not
start them as two separate servers.

| Workspace | Configuration | Requested database |
| --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` |
| Sierra Life (Factory) | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` |

Keep your real existing connection URLs and credentials outside the ZIP. Life
does not fall back to the Healthcare database. The fixed `/life` mount owns Life
business requests; Healthcare remains at the root.

## Schema compatibility

0155 adds no migration and retains all existing migration files unchanged. A
database pair already current for 0153/0154 requires no schema change for 0155.
The expected heads remain:

- Healthcare: `20261107_0151_federation`
- Life: `life_0009_central_scope`

If `--check` reports an older or incompatible schema, follow the reviewed
preview/apply procedure in `START_HERE_0153.md`. Do not stamp, downgrade or reset
an existing database to bypass the check. Factory transition safeguards remain.

## My Delivery Requests — Review & Decide

Open the individual request from My Delivery Requests. On desktop the requested
and proposed stock details use the main content area, with a compact decision
panel on the right. On narrow screens the panel sits close to the proposed-item
section. No record queue is added to the opened detail page.

The panel shows the current response status and coverage for each requested
item. Original requirement coverage and physical replacement quantities are
different concepts. The existing Item Master has no authoritative unit-of-measure
field, so this release does not invent units or total different products together.
The actual replacement items and selected batch quantities remain visible in the
proposal details. Accept/Reject appears only when the authenticated original
requester is authorized to decide the current response.

## Warehouse — Approval Required

Review & Send shows the approval requirement calculated from the actual stock
response. It follows the existing business rules:

| Response | Approval Required | Result |
| --- | --- | --- |
| Exact requested original items and quantities, with valid eligible batches | No | Existing automatic approval |
| Replacement, partial or another non-exact supply proposal | Yes | Original requester decides |
| All Unable to Deliver, without alternative supply | No | Automatic inability outcome |
| Unable lines mixed with proposed non-exact supply | Yes | Original requester decides the proposed supply |

When approval is required, the original requester is selected automatically and
Select Approver appears. The popup shows only that person's actual identity;
Confirm and Cancel do not substitute another user. No Admin/Supervisor override
or additional approval chain is introduced. The calculated checkbox cannot be
used to bypass a required decision or force requester approval of an exact match.

This control belongs to the Warehouse-response stage. The existing first-stage
Delivery Request approval before Warehouse processing is unchanged.

## Existing 0154 behavior remains

Celiac intake remains dedicated and permits zero optional item lines. Mandatory
replacement radios start blank. Fresh stock responses do not preselect items,
batches or quantities. Single-item Qty to Satisfy remains immediately available.
Original Only, Item-by-Item and applicable Group Replacement flows remain.

View Draft inspects saved state; Continue Draft explicitly resumes it. Browser
drafts retain their existing tab-local, workspace/user/request/revision-scoped
storage. They do not reserve stock or move between computers. Sending always
revalidates current stock on the server.

Unable to Deliver clears the affected unsent selections and applicable provisional
commitments. A collective basket touching an Unable line must be rebuilt for
remaining members; independent line drafts stay intact. Finalized history remains.

## Verification and deployment files

See `IMPLEMENTATION_REPORT_0155.md` and `tests155/README.md`. Verification fixtures
are for disposable local PostgreSQL databases containing synthetic data only;
never run them against business data.

The existing DigitalOcean-compatible root configuration is included. This update
does not deploy the application or alter either production database. Keep cloud
credentials, OAuth settings and other secrets in your existing configuration.
