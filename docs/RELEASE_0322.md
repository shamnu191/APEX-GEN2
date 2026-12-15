# APEX GEN2 0322 — Quarantine access, compact dispatch and password recovery

## Release scope and recovered source

This complete application continues the exact `APEX_0321_Inventory_Quarantine_Schedules_GL_ASN_Complete.zip`. Its input SHA-256 is `449bedb098f7aee89f643a4b6a002593f5983665cd2490b7a51c782d22e34639`. The interrupted 0322 source tree, original implementation brief and verification evidence were recovered and compared with that baseline. Completed changes were retained. The remaining notification-opening issue and final packaging are recorded in the verification section below.

The architecture remains one application and shared login with two independent PostgreSQL stores: Healthcare `defaultdb` through `DATABASE_URL`, and Life `apex_sierra_life` through `SIERRA_LIFE_DATABASE_URL`. Workspace transactions, migration histories, permanent BIGINT identities and signed intercompany messages remain separate. Dispatch changes do not directly insert stock into the other workspace.

## User-visible changes

### Administrator Quarantine access

An existing Administrator's full account-save request now accepts the separately assigned Life Quarantine permission. The existing protected-role validator continues to reject unrelated Administrator grant changes. Quarantine View, Edit and no access persist through the existing User Access mechanism, including a repeated save of the same operation. An Administrator's role alone does not grant Quarantine release authority.

Quarantine authorization and legitimate Warehouse placement/dispatch access no longer depend on production-line staff membership. Manufacturing actions retain their assigned-line restrictions. Permission revocation is checked on the next protected request; a cached page cannot authorize a release or dispatch.

### One Life Dispatch Request list

Sierra Life uses **Warehouse → Dispatch Request** for authenticated Healthcare delivery requests. The redundant Life Delivery Request navigation and operational entry points are retired; historical records and integration references remain stored. Healthcare Delivery Request is preserved.

Dispatch Request and Ready to Dispatch use the same authoritative stock-selection service and remaining quantities. A record's appearance in two views does not reserve stock twice. A fulfilled request cannot be reopened for another dispatch through an old link.

### Compact single, multiple and partial dispatch

**Warehouse → Ready to Dispatch** opens a compact table with selection, reference, item, ready quantity, batch and dispatch quantity. Page size defaults to 10, and search applies on Enter or Search. Users can select individual rows, the eligible current page, or selections across pages and orders. Unselected quantities remain unchanged.

**Dispatch Selected**, or opening a pending Dispatch Request, loads one compact confirmation interface. It shows the item, request/ready limit, eligible batches, manufacture/expiry dates, available quantity and editable dispatch quantity. FEFO supplies the initial proposal. Batches and quantities can be changed before **Confirm Dispatch**. No Healthcare warehouse, rack, transport or extra confirmation stage is required in this compact flow.

The server validates the current stock, permissions, source request, order line and exact permanent identities again when confirming. It locks affected records, posts one Life stock issue, records fulfillment and creates the signed outbound dispatch atomically. A selection across orders keeps separate source-linked loads under one permanent confirmation. Partial quantities remain eligible for a later operation; completed quantities leave the ready list.

Existing approved prepared picks can be selected without double-reserving their stock. Their original quantity and exact physical-position provenance remain intact. Partial transfers record the consumed portion separately. Subsequent use or cancellation of the original prepared load works only on its remaining portion. Existing international/customer shipment behavior remains available through its existing path.

Duplicate clicks reuse the same operation identity. If the confirmation response is lost after commit, the browser preserves the original identity and exact payload for a safe retry. A changed payload cannot reuse a completed confirmation. A definite validation failure leaves the draft available for correction. Failed validation across multiple orders rolls back the complete local operation.

The affected content region and cache datasets refresh after success. The common page shell and committed filters remain in place. The refresh endpoint returns authenticated page HTML for that bounded view; this is not a claim that only changed-row bytes travel over the network.

### Dispatched and Healthcare arrival

**Warehouse → Dispatched** is a monitoring register. It shows dispatch and source references, date, item count, dispatched/received/outstanding quantities, synchronization state, Healthcare receipt references and discrepancies. Its compact lifecycle is:

**Dispatched → 🚚 Pending Arrival → Received at Healthcare**

Sending a dispatch does not create Healthcare inventory. The signed event creates the pending inbound receipt; authorized Healthcare Warehouse staff choose the actual receiving destination and complete the established receipt process. Partial receipts remain partial, and only authoritative receipt totals complete arrival. Damage and other discrepancies remain visible after arrival.

Life receives signed acknowledgements through the existing inbox/outbox mechanism. An interrupted synchronization retains the committed source movement and retries its original event. An already acknowledged dispatch does not become pending again solely because a later event for the same order awaits delivery. There is no second manual Life arrival-confirmation action.

### Release to Inventory

The Quarantine button now reads **Release to Inventory**. It retains the approved sequence:

**Production completed → Quarantine → Quality release → Pending Allocation → Warehouse placement → Available inventory.**

Quarantine staff do not choose a warehouse or rack. Partial release leaves the rest quarantined. Unplaced released stock cannot appear as dispatchable inventory. Existing allocation services create the physical placement once.

### Password recovery and one-time passwords

Login, forgot-password, mandatory password change, self password change and unavailable/expired reset states use the shared existing APEX login shell. This preserves branding, background, logo, visual panel, typography and responsive styles. The broken stylesheet links in the former reset templates are corrected.

An explicit login submission first discards obsolete browser authentication and validates the credentials actually entered. A consumed one-time password is rejected on normal login with **Incorrect username or password**, without creating a new mandatory-reset context.

A successful password change locks the permanent user, validates the active credential/version, replaces the password hash, clears the completed mandatory-reset flag, advances the authentication version, revokes prior credentials and consumes outstanding federation codes in one transaction. The replacement browser credential is bound after commit. Administrator-issued resets use the same canonical revocation service. Failed transactions retain the prior valid state; concurrent changes allow one successful rotation.

Every reset screen has a protected **Back to Login** action. It exits the current browser recovery context and clears its temporary authentication without clearing a legitimate server-side mandatory-reset requirement. Valid temporary credentials still require the password change. Invalid or expired forms retain a usable Back action. Authentication responses are private and not cached.

Life password routes remain centralized. No Life mirror password is rewritten. Microsoft OAuth provider and callback behavior is preserved, including applicable user-bound mailbox authorization state during password rotation.

### GL pane

The installed GL is **Healthcare Warehouse Guarantee Letter**. Its register pane uses smaller card gaps/padding, a bounded left track, wrapping references/descriptions and a preview table without the unnecessary fixed minimum width. Numeric values retain their alignment. The desktop split becomes a single column at the existing narrow-screen breakpoint.

This is a CSS-only Guarantee Letter layout correction. The source contains no separate General Ledger accounting screen. GL routes, models, queries, saved document snapshots, PDF logic, templates, JavaScript and ASN operations are unchanged from 0321. Existing scroll containment remains available for genuinely wide numeric/date content.

## Migration and deployment

| History | Final revision | 0322 change |
| --- | --- | --- |
| Healthcare local | `20261214_0321_gl_asn` | No new revision |
| Healthcare cloud | `20261214_0321_gl_asn` | No new revision |
| Sierra Life | `life_0037_dispatch_confirmation` | One additive revision after `life_0036_factory_controls` |

The Life revision adds BIGINT dispatch confirmation and prepared-stock attribution tables, an optional signed Healthcare receipt reference, the canonical Dispatch Request notification type and transactional cache triggers. Existing prepared picks are not rewritten. Previously applied migration bytes remain unchanged. No new mandatory environment variable, Python dependency, database or service is introduced.

Use the existing updater or configured DigitalOcean PRE_DEPLOY command `python -m deploy.predeploy_gate --migrate` with the existing paired database configuration. Preserve the current database URLs, permanent instance identities, reviewed pairing, signing keys and uploads. The upgrade does not automatically repair pairing or repeat a Factory history transition. Follow [the existing deployment instructions](../DIGITALOCEAN_DEPLOY.md).

The complete production tree retains the Docker configuration, deployment gates, both migration manifests, Life UOM reference catalog and approved document assets. Verification programs, test databases, generated fixtures, virtual environments, bytecode, private runtime environment files and temporary logs are excluded from the deliverable.

## Verification and evidence

The recovered results were inspected against the production source. All 25 authentication files match the hashes captured after their passing functional checks. The GL stylesheet matches its verified hash, and 13 related GL backend/template/JavaScript files remain identical to 0321. Earlier failed diagnostic attempts were not counted as passing end-to-end runs.

| Area | Executed evidence |
| --- | --- |
| Authentication | 19 passing actual Flask HTTP/PostgreSQL acceptance groups: consumed OTP, stale browser state, current password, Back, invalid CSRF, administrator reset, signed introspection, logout, rollback, concurrent rotation and Life routing |
| Authentication interface | 7 passing checks of actual rendered responses and the shared branded shell in jsdom |
| Administrator Quarantine and warehouse access | 22 passing entries covering save/revoke/retry, explicit grants, production-line separation, navigation, cache registration, GL availability and independent database identity/schema checks |
| Compact dispatch interface | 23 focused interaction cases and 11 full-page integration cases in jsdom using production scripts; full-page fixtures were rendered by Flask against isolated PostgreSQL |
| GL layout | 8 template/DOM/CSS groups, including long references, large quantities, linked/unlinked ASN controls and unchanged technical table identities |
| Dispatch core | Actual database checks for multi-order selection, partial prepared/free stock, immutable source quantities, duplicate confirmation, changed-payload rejection, remaining legacy load, request limits and complete fulfillment |
| Dispatch guards | Actual checks for holds, quality state, expiry, future manufacture, regulatory restriction, manual hold, inactive items, wrong physical positions, competing stock operations and atomic rollback |
| Final stock/release guards | 11 passing groups covering prepared positions, lost confirmation response/retry, partial Quality release, unplaced-stock exclusion and idempotent Warehouse allocation |
| Cache and performance | Actual PostgreSQL comparison and invalidation after a separate session's committed change; server work remains bounded to the requested view |

The isolated database checks use distinct local Healthcare and Life stores, the application's actual migration/services, real HTTP handlers and signed in-process transport. UI tests stub the transport after rendering actual application pages; they do not replace the separate database transaction checks.

### Recovery completion and final gates

The final unresolved failure was a 404 when an authorized warehouse user opened a Dispatch Request notification. The generic notification route's native-purchasing ORM filter contradicted the explicit factory customer-order scope. The correction uses a narrowly scoped identity query with the same verified peer, customer and supplier conditions. Ordinary purchasing restrictions remain enforced, and the target's own current permission is rechecked.

**19 focused recovery checks passed** against the existing isolated paired-database fixture. They cover the exact notification redirect, pending request page, live batch review, feed and activity list, customer-scope revocation, Dispatch Request View revocation while Shipping Edit remains, recipient isolation, restored access and unchanged stock/dispatch totals. The saved signed receipt was also rechecked: 20 received units reconcile to 19 good plus one damaged, and the monitoring screen retains the discrepancy. The direct unread-count regression passed separately: marking the exact notification unread increased the count by one; opening it reduced the count by one; repeating the open did not change it again.

The final production source check passed for **1,818 Python files**, **four changed JavaScript files**, **25 changed templates** and **634 migration hashes**. All **3,230 original application files** are retained. Both local and cloud source-only deployment gates passed, including the Life reference catalog and source-integrity checks. The actual isolated database invariant check reconfirmed the independent heads, BIGINT identities and reciprocal pairing.

The final archive is assembled from the verified complete source tree. ZIP CRC validation and a byte-for-byte hash comparison of every archived member against that tree are required before delivery. Production changes are limited to this release's recorded areas; verification scripts and local test data remain outside the archive.

## Measured performance

The authentication comparison used seven alternating actual login runs per variant. Query count decreased from **21 to 15**. Median wall time was approximately **156.8 ms before and 156.5 ms after**; password verification dominates that path, so a latency improvement is not claimed. Database time was slightly higher in this shared-host sample.

Ready-list verification compared the retained legacy form and the new compact list on the same isolated data. The larger fixture added 500 work lines, 1,000 batches and 2,000 physical/quarantine positions. The new live page used **42 queries versus 47**, with **four physical-balance queries versus six**. Query counts stayed the same between small and larger fixtures, showing bounded page access rather than a per-row increase.

On the larger fixture, the new live page median was about **948 ms**, compared with about **1,005 ms** for the legacy form. The three unchanged warm-cache validations took approximately **40–85 ms**, returned HTTP 304 and performed no physical-balance queries. The lightweight authorization/revision path still made database queries; this is not zero-query caching. A subsequent committed change in another session invalidated the cached view and returned updated data. Exact review/confirmation always revalidates authoritative stock. These are isolated measurements, not production or WAN latency guarantees.

## Limits and preserved behavior

- Native Chromium could not launch in the verification environment because its required IPC socket was denied. Actual HTML, JavaScript interactions and CSS bindings were checked, but native screenshots and visual responsive acceptance were not completed. Populated GL layout checks used explicitly synthetic DTOs through the unchanged production templates; the actual HTTP register fixture was empty.
- Microsoft live OAuth, external email, live DigitalOcean infrastructure and the production databases were not accessed during this build. Signed workspace transport was exercised in process against the isolated stores; external-network delivery timing was not measured.
- Existing prepared shipments with invalid or ambiguous historical provenance retain their existing protected correction path. The compact confirmation does not fabricate stock, silently rewrite original prepared quantities or bypass live eligibility.
- The existing DOE action for eligible cancelled Sales PO lines is preserved. Its relevant fulfillment/import/quantity/UI/template files are unchanged from 0321. This is a source-preservation check; no new DOE business behavior is introduced in 0322.
- This package is prepared for the existing deployment process. It has not been deployed and has made no changes to the live ERP.

See [START_HERE](../START_HERE.md) and [Factory operating sequence](FactoryFlow-Operations.md) for normal use.
