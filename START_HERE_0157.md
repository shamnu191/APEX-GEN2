# APEX GEN2 0157 — Start here

## Use this complete application

1. Extract this ZIP into a fresh folder. The application root is `APEX_GEN2`.
2. Retain your existing root `.env` beside `run.py` and `RUN_APEX.bat`.
3. Keep the existing signing, federation and encryption keys stable. Replacing
   them can invalidate authenticated sessions or encrypted integrations.
4. Run `SETUP_APEX.bat` to install the pinned application dependencies.
5. Run `RUN_APEX.bat --check` to validate both database targets and the selected
   migration histories. A current 0156 Healthcare database needs the new 0157
   migration before normal application use.
6. Use the established reviewed migration procedure below, then rerun the check
   and start the application with `RUN_APEX.bat`.

The root runtime hosts both independent components with one login and the
existing workspace switcher. Do not run them against a shared business database.

## Permanent database arrangement

| Profile | Connection variable | Database | Current migration head |
| --- | --- | --- | --- |
| Sierra Healthcare | `DATABASE_URL` | `defaultdb` | `20261111_0157_po_notices` |
| Sierra Life (Factory) | `SIERRA_LIFE_DATABASE_URL` | `apex_sierra_life` | `life_0009_central_scope` |

All Healthcare business modules, including New PO notifications, use Healthcare's
database. All Life business modules use Life's separate database. The established
Healthcare identity service remains the shared authentication authority; Life
business sessions do not query Healthcare PO data.

## Healthcare migration required

The new revision `20261111_0157_po_notices` descends from
`20261107_0151_federation`. It adds canonical PO/expiry fields to the existing
notification framework and a small PO-event delivery table. It does not copy PO
business details or backfill old POs as new alerts. The migration checks the
Healthcare database identity before changing the schema.

The revision is present in both retained Healthcare histories. Preserve
`HEALTHCARE_MIGRATION_PROFILE=cloud` for an existing cloud-history database, or
`local` for an existing local-history database. Server location alone does not
determine which history applies. No Life migration is added by 0157.

For an authorized local update, use the existing preview/apply workflow from the
application root. The preview contains the actual target and review digest:

```bat
".venv\Scripts\python.exe" tools\database.py healthcare preview --file healthcare-0157-review.json
```

Review that file and confirm the expected Healthcare database, its identity,
history and proposed migration. Apply that exact review with the returned digest
and the actual reviewed database name:

```bat
".venv\Scripts\python.exe" tools\database.py healthcare apply --file healthcare-0157-review.json --confirm REVIEWED_SHA256 --expected-database REVIEWED_DATABASE_NAME
```

On an equivalent Unix environment, use its Python executable and forward-slash
paths. Do not use `stamp`, reset, forced downgrade or migration-row deletion to
bypass an identity or history mismatch. Retain the established backup and recovery
procedure when performing a real update.

The inherited DigitalOcean web-service and guarded PRE_DEPLOY configuration are
included for continuity. They were not invoked against DigitalOcean or a live
database during this work. `DIGITALOCEAN_DEPLOY.md` describes that existing setup;
`DIGITALOCEAN_UPDATE_0156.md` is the previous release's update record. Use the
0157 heads and migration requirement above when reviewing a future update.

## Healthcare New PO attention

New, successfully committed Sales POs enter the existing notification framework.
Manual creation, approved Request to Add PO and applicable Excel/import creation
paths are covered. Ordinary edits, failed transactions and rejected requests do
not create a new-PO event.

Eligible active Sales users receive their own notification according to the
existing canonical PO-line assignments, supervisor scope and permissions. The
system rechecks current access when listing or opening an alert. A broad area
label does not grant access to an otherwise unassigned PO.

Notifications shows one **New Purchase Orders Added** attention group with the
current user's unviewed, unexpired eligible count. **View New POs** opens a
newest-first list with ten rows per server page. Opening this list leaves every
PO unviewed.

Each **View** button opens a compact summary of the authorized PO fields and
lines. The summary omits restricted financial fields. After the summary loads
successfully, the browser acknowledges its signed receipt and only that user's
notification is marked viewed. The list and group count update automatically.
Other users keep their independent unread state.

New PO attention expires after seven elapsed days. Timestamps are compared in
UTC and displayed in Asia/Riyadh. Expiry is enforced by active queries without
requiring a cleanup job. The actual PO, its lines, history, invoices and delivery
relationships are retained.

Delivery uses a durable event queue in Healthcare's existing database. Bounded,
set-based delivery runs through the existing authenticated notification refresh
and page requests. It does not broadcast inside the PO-creation transaction.
The Healthcare Flask application also registers the optional
`notifications-dispatch-new-pos --limit 100` command for an established worker
integration; normal page/poll delivery does not require a new scheduler.

## Healthcare PO-line order

The selected Sales PO preview and related item/detail/picker queries use numeric
ascending line order. `00010`, `00020`, `00030`, `00040` retain their displayed
leading zeros. Numeric labels sort by magnitude without integer casts, including
long historical identifiers. Text labels and blank labels have a stable fallback
order. The outer PO queue and chronological histories retain their own ordering.

This change does not rewrite line numbers, IDs, quantities, prices or assignments.
Life Sales Orders and Life's business notifications are unchanged.

## Login, workspace choice and animation

A user with access to both profiles sees **Choose Your Workspace** immediately
after explicit login. Each choice uses the established workspace-themed entry
animation and opens that profile's Home page. A single-profile user automatically
enters the only permitted profile through the same entry flow. The page offers
no inaccessible choice. An account without an authorized profile cannot enter.

The header workspace switcher, its confirmation and existing animation/readiness
behavior remain available after entry. Entitlement is checked on the backend.
Healthcare Admin remains the central user/role administration surface; a Factory
account alone does not receive Administrator rights.

## Persistent sessions and explicit Sign Out

Both profiles use persistent HttpOnly, SameSite=Lax cookies; the existing
production configuration requires HTTPS-only secure cookies. The browser stores
an opaque authenticated credential in its signed session cookie. The server
stores only its hash in the established durable credential table and validates
the account and credential on protected requests.

The practical persistence limit is a rolling 365-day server/cookie horizon, with
renewal during ongoing use approximately monthly. An inactive credential can
expire; this is not immortal authentication. Each account is bounded to twenty
active central/delegated credentials. Switching profiles reuses a valid delegated
credential rather than issuing an unlimited series of sessions.

Refresh, module navigation, browser restart, temporary transport failure and
component restart do not by themselves require a new login. A normal application
update preserves valid sessions when the database and signing keys remain stable.
Temporary validation outages fail the current request without silently erasing
an otherwise valid credential.

**Sign Out** now consistently applies account-wide ERP signout: it revokes
active credentials and pending entry codes, clears application cookies and
sensitive client state, and rejects replay of the old credentials. Mandatory
account disablement, administrator revocation, permission changes, password
changes and identity-provider requirements remain enforced.

Existing Microsoft 365 OAuth is the mailbox integration in this application.
Its encrypted token storage, refresh and provider reauthentication requirements
remain in force. A persistent ERP session does not bypass Microsoft's policies.

## Verification and retained workflows

`IMPLEMENTATION_REPORT_0157.md` contains the requested twelve-part report and the
A–R acceptance matrix. `tests157/README.md` describes the guarded local test
harness. `tests157/VERIFIED_RESULTS_0157.json` records actual current-release
verification and distinguishes external/provider limitations from local tests.

The 0155 approval panel, 0154 delivery workflows, 0156 identity labels, compact
export chooser and pagination are retained. Historical reports under older test
directories remain historical evidence; they do not replace the 0157 results.

No deployment, GitHub push or production database change was performed.
