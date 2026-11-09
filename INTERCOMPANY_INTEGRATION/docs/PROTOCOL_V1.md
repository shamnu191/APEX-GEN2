# Authenticated application boundary — v1

## Ownership and source separation

Each application has its own `app/federation/` transport/authentication code and its own `app/independent/` aggregate adapter, registry, models and outbox. They are physical source copies, not imports or symlinks into the other application. The integration folder contains documentation and test orchestration only. Updating one application does not replace files in the other. Changes to these contracts require compatible versioned updates; independence does not remove the need to preserve communication compatibility.

Each runtime opens exactly one SQLAlchemy engine. The application identity is compiled into its own `app/federation/__init__.py`; a browser workspace value cannot select a database. Connection and request guards compare `apex_database_identity.workspace` before business queries. Distinct UUID identities are pinned through `intercompany_peers`. Internal identifiers remain BIGINT; cross-company references use explicit mappings keyed by source instance, table and external identity.

## Transport

Service operations are `POST /_integration/v1/<operation>`. These endpoints are not browser administration pages. They require a server-only `FEDERATION_SERVICE_KEY`, source identity, current timestamp, cryptographically random nonce and HMAC signature. Request and response MAC domains differ. Timestamp tolerance is 120 seconds; a unique database-backed nonce rejects replays. Each retry generates a fresh transport nonce while retaining the same business event ID.

Origins come only from server configuration. HTTPS is mandatory except for local loopback. Connection timeout is bounded; payload and response sizes are bounded. Error responses are authenticated and carry meaningful failure status. A failed request is never displayed as an empty successful business result. Secrets and database URLs never belong in HTML or JavaScript.

The service credential trusts the two application servers. Rotate it together through their private environments. `INTERCOMPANY_SIGNING_KEY` signs the existing business event envelopes separately; retain it for pending historical messages until a reviewed key rotation is designed.

## Central identity

Healthcare owns login credentials, account activation, Administrator status, Factory Account entitlement and personal OAuth credentials. Life never connects to the Healthcare database. A Life login uses a one-use, 90-second authorization code, browser state and a server-side PKCE verifier. The code exchange returns an opaque login token; Healthcare stores its hash. Applications use separate signed cookies and session secrets.

Every authenticated Life request introspects that token through Healthcare. Inactive/removed accounts, revoked tokens, changed authentication versions, password-change requirements and removed Factory entitlement deny access. No browser stock or permission cache substitutes for this check. Life stores a local BIGINT actor and an external identity mapping, a password sentinel, and its independently administered business grants/roles. No user password hash or personal OAuth token is transferred.

Healthcare logout revokes that user's Life sessions. Life logout revokes its central session and uses a short one-use signout handoff to clear the matching Healthcare login. A different central user's session is not logged out accidentally.

## Reviewed operation families

| Operation | Destination | Purpose |
| --- | --- | --- |
| `status`, `pair` | Either | Validate distinct database identity and pin the intended peer; existing different peers cannot be overwritten. |
| `events` | Either | Validate, lock and apply the reviewed business aggregate with revision/inbox checks. |
| `queue/status`, `queue/retry` | Either | Bounded pending/error list and explicit retry through Healthcare Admin. |
| `identity/session/exchange`, `introspect`, `revoke`, `signout` | Healthcare | One-use login exchange, live account validation and logout. |
| `identity/password` | Healthcare | Check the current authenticated password for an existing sensitive action, without copying credentials. |
| `identity/users`, `identity/admins` | Healthcare | Bounded canonical identity lookups for actor and notification mappings. |
| `settings/sender` | Healthcare | Nonsecret centrally managed ERP sender metadata. Life's actual mail transport uses its own private server configuration. |
| `control/permissions/read`, `write` | Life | Validated central Administrator grants, conflict detection, target-instance binding and local audit. |
| `control/roles` | Life | Independent business role/Supervisor relationship, without enabling Life Admin. |
| `control/scopes/read`, `write` | Life | Factory supplier scope with explicit deny-all support. Legacy scope remains until an Admin changes it. |
| `control/navigation/read`, `write` | Life | Central management of Life's local presentation labels/grouping/order using its reviewed registry. |
| `control/tables/catalog`, `read`, `write` | Life | Central management of Life's own table defaults using established validation/version rules. |
| `registry` | Life | Current full business registry and permission keys. No runtime source copying or schema installation. |
| `mappings/resolve` | Life | Resolve permitted historical Healthcare links to the correct Life record. |

Central control operations independently validate an active Healthcare Administrator and target identity through the authenticated identity API. All browser forms remain in Healthcare, with its CSRF protection. Life's Admin/user/permission/module-management browser routes return 404/403, including for the shared Administrator. Life permissions are written only in Life, audited there, and acknowledged/audited in Healthcare. Stale permission and table versions are rejected rather than silently overwritten.

## Business lifecycle

Healthcare's existing Sierra PO placement commits its own authoritative PO change and outbox record. Life receives the reviewed request aggregate and stores its own Factory-side order and cross-reference. The integration transfers the required intercompany order context, mapped item/supplier identities, documents and history; it does not copy Healthcare Inventory, Sales Orders, invoices, bookings or holds.

Factory accept/confirm/revise/readiness/dispatch actions remain Life-owned. Quantity deviations are returned to the original Healthcare requester for the existing explicit decision. Factory dispatch creates an actionable incoming Healthcare receiving record. **It does not post Healthcare stock.** Only Healthcare's authorized physical receiving transaction changes Healthcare Inventory. Receipt acknowledgements sent back to Life are historical customer-receipt projections and do not post Life stock.

Native Life business records are owned by Life. Its independently created purchase/sales/inventory records do not automatically become Healthcare records. Healthcare is one mapped intercompany customer; Life's local customer and sales-order mapping structures remain available for future external-customer development. This release does not invent Manufacturing or external-customer workflows.

## Transactions, retries and acknowledgements

A local business mutation, audit and outbox append commit in one local database transaction. Delivery applies one envelope in the receiving database under the existing aggregate locks, mapping rules, revision checks and unique inbox ID. A source acknowledgement is recorded only after authenticated remote success.

If the destination is unavailable, the source outbox retains the pending event and error. If the destination commits but its response is lost, repeating the business event returns the existing inbox result; it does not create a duplicate order, confirmation, dispatch or receipt. No transaction pretends to atomically commit both PostgreSQL databases.

Healthcare Admin → Intercompany Delivery shows outstanding local and remote events with retry. The worker performs bounded delivery outside the ordinary page response; `tools/intercompany.py deliver` can also be scheduled independently for each app. Existing concurrency, stock eligibility, FEFO, quantity formulas and physical receiving validations remain server-authoritative.

## Existing Factory transition

The completed 0149/0150 transition marker, mappings, Factory confirmations, dispatches, documents and acknowledgements are retained. New 0151 migrations do not recopy or delete the source records. The old direct dual-database transition implementation is historical compatibility source, not a runtime route. The 0151 `factory_transition.py` command verifies an existing completed Life transition and refuses to manufacture one.

An installation that has not completed its old reviewed transition must use the matching old build on local backup copies to complete and verify it before separating applications. Never remove the cutover guard, rewrite a database identity, stamp migrations, or copy all Healthcare tables as a substitute.

## Future deployment

Maintain separate repositories/source roots, images, environment secrets, migration jobs and release/rollback processes. The provided examples deliberately disable automatic GitHub deployment. Use sufficient threads for the authenticated callback pattern (the supplied web process defaults to four threads and a bounded pool). No cloud service, external identity provider, TLS certificate or mail-provider delivery was deployed/tested by this local release.
