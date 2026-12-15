# APEX GEN2 0325

15 December 2026 · Complete application update from 0324

## Deployment

Back up both workspaces, retain the current private environment and uploads, and run the existing PRE_DEPLOY job `python -m deploy.predeploy_gate --migrate`. The application retains a shared login and independent PostgreSQL connections, stock ledgers, transactions and migrations. Healthcare uses `DATABASE_URL` for `defaultdb`. Life uses `SIERRA_LIFE_DATABASE_URL` for `apex_sierra_life`.

| History | Forward revisions from 0324 | Head |
| --- | --- | --- |
| Healthcare, existing local or cloud profile | `20261215_0325_catalog`, `20261215_0325_raw` | `20261215_0325_raw` |
| Life | `life_0041_catalog_recovery`, `life_0042_raw`, `life_0043_refs` | `life_0043_refs` |

Preserve both database instance identities, reciprocal pairing and signing keys. Keep automatic delivery enabled. The combined server starts the existing delivery workers in the background. New installations need the normal separate pairing setup. The deployment gate leaves peer identities untouched. After upgrade, check readiness and both workspace entries. Inspect any delivery failure in Intercompany Delivery and the catalog counters in Life Master Data → Finished Products. A delayed acknowledgement is retried using the original event identity. Check the saved document before initiating another transaction.

## Operating changes

**Production and QA.** The permanent Life PO item reference leads each visible line. Split schedules retain the original suffix. A blank reference can be restored only from a verified root line and existing sequence. Quarantine lists and both confirmation dialogs show actual batch details. QA Approved records the decision while the goods stay in quarantine. Release to Inventory consumes the approved quantity and sends stock to Pending Allocation. The finished product name leads the placement views, with the FGR identifier preserved for tracking. The protected quarantine warehouse is excluded from selectable destinations.

**Finished goods.** Warehouse remains the dispatch location. Factory Finished Products remains informational. New factory delivery requests in Healthcare Procurement stay paused. Healthcare Open Orders and full details use the confirmed warehouse receipt ledger. Received includes good and damaged units and excludes missing units. It overlaps Produced. Placement acts only on unplaced good stock. Confirmed arrival travels back to Life through the signed acknowledgement.

**Raw materials.** Life Inventory → Raw Material Delivery Request has Available Materials and Requests. Existing Life Inventory list grants initialize the new module on upgrade. Subsequent grants are independent. Staff see their own requests and any direct reports allowed by the existing requester scope. Healthcare Warehouse → Raw Material Request has separate View and Edit grants. Warehouse Receipt and Pending Allocation retain their own rights.

1. Search the eligible Healthcare list, enter one or more quantities and submit. The source rechecks availability. A request creates no physical stock or reservation. The server uses the maintained raw item type identity. Initial and newly designated types use the normalized exact Raw Material or Raw Materials master label. The role survives a rename.
2. Before dispatch, a Life editor verifies the exact source item and an existing active Life raw material. The unit must match the Healthcare item's stored unit code and an active standard Life unit. The supported Healthcare codes are H87, XCT, XPK and XBX. Use whole Healthcare stock units. No conversion, product-name match or duplicate master creation occurs. Check the stored unit on older piece-default items before confirming. A mismatched or inactive link stops the transaction and needs master-data review.
3. Healthcare opens the request and confirms selected FEFO batches and quantities. Position locks and current reservations, expiry and remaining demand control the issue. A signed dispatch and its physical issue commit together. Quantities already in transit count as dispatched.
4. In Life Warehouse Receipt, open the Sierra Healthcare shipment and record actual quantities. Leave units still in transit open. A declared shortage closes only the accounted quantity and remains identified as a discrepancy. Damaged units count as received. Only good units create inventory. Place some, all or none at receipt. The balance uses the existing Pending Allocation and RawLot tracing workflow. Placement cannot add to Received.
5. Review the dispatch and receipt references on either request screen. Tracking updates use the local change clocks and signed acknowledgements. Stock choices and submission keys come from live requests. If a workspace is temporarily unreachable, the saved document remains visible with synchronization pending.

**Finished product recovery.** Local IDs can differ. A previous dependency on shared supplier links could block valid signed catalog items. A catalog-specific relationship now uses the paired database identities and the verified supplier and manufacturer records. Corrections have audit records. Shared procurement links remain intact. The migration queues a fresh check of existing source records, including unchanged items. The worker resumes bounded batches and retains genuine conflicting identities for review. Deactivation, withdrawal and reactivation preserve the product identity. Data from an older signed revision cannot supersede newer state.

**Login and switching.** The old route imposed a three-second wait and made repeated prepare, status and page requests. One switch now runs authorization during the animation. The target revalidates identity and permissions before showing its Home screen. A matching valid session is reused and fresh SSO remains available. Optional components load separately. HTTPS login forms retain the same-origin referrer required by strict CSRF validation and suppress it across origins.

## Checks performed on isolated data

### Finished products and receipts

| Check | Observed result |
| --- | --- |
| Two batches of one product, both QA dialogs | The batches were distinguishable. Approval of 60 moved zero units. Release of 40 and placement of 10 left 30 pending. |
| 0324 historical upgrade | All 24 item references retained their original values. Nine earlier pending rows displayed product names. A separate imported blank reference was restored from its original mapping. |
| Duplicate products and saved layouts | Suffixes 1 and 3 stayed visible in both order screens with saved hidden, narrow and reordered layouts. The restricted viewer could not see line 2. |
| Partial finished goods dispatch | Issuing 4 of 10 left 6 ready. Replay created no second issue. |
| Healthcare order of 1,000 | Confirmation of 100 including 5 damaged allowed 95 good. Initial placement of 40 left 55. Both Healthcare views showed 100 before acknowledgement. A lost acknowledgement and retry left 100 on both sides. |
| Further placement | Placement of 56 against 55 failed. Two placements of 15 left 25, with Received still 100. Split destinations and the alternate dialog passed. Rollback-only checks covered missing units and an inactive dispatch. |
| Existing receipt paths | Chromium checks covered international supplier presentation, local full and partial receipts, saved receipt navigation, lost response, large IDs and view-only restrictions. |

### Raw materials

| Step | Healthcare available | Life received | Eligible placed stock | Pending placement |
| --- | ---: | ---: | ---: | ---: |
| Request 100 against 200 | 200 | 0 | 0 | 0 |
| Dispatch 60 | 140 | 0 | 0 | 0 |
| Confirm 60 good and place 40 | 140 | 60 | 40 | 20 |
| Dispatch, receive and place the final 40 | 100 | 100 | 80 | 20 |
| Place the remaining 20 | 100 | 100 | 100 | 0 |

The signed shipment appeared in the Life queue. Both request histories reached Received. The final placement retained exactly two inventory receipts and two arrival records. Simulated acknowledgement losses, event retries and resubmitted action keys preserved the quantities.

- The mounted Chromium flow exercised the mapping picker, two materials, three batches, Select All, manual placement and a discrepancy. A second test exercised two partial arrivals on the same shipment. For 25 dispatched, 22 good, 2 damaged and 1 missing produced 24 received and 22 inventory units.
- Competing transactions could issue only one 70-unit pick against 100 available. Concurrent identical submissions returned one dispatch. Signature tampering, changed retry content, expired stock, excess requests, missing discrepancy remarks and incompatible units were rejected. Prior demand remained visible after stock became unavailable.
- A Life editor without Healthcare access or a production assignment submitted a request. View-only users could read and received HTTP 403 on writes. Another requester's records stayed outside the restricted request history. Item and position IDs above JavaScript's safe integer range survived transport and browser form submission.
- A native supplier receipt accepted its confirmed 12 units and rejected both a retry and excess. An independent decimal direct receipt preserved 0.125. A separate shortage request created one 10-unit coverage link after retry and created no intercompany material request.

### Catalog reconciliation

The following counts are from an isolated **158-item synthetic backlog** of unchanged blocked source identities. They are not an assessment of the live catalog. Resolved overlaps the created, updated and already-current outcomes.

| Scanned | Created | Updated | Already current | Deactivated | Resolved | Retrying | Unresolved |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 158 | 155 | 2 | 1 | 0 | 158 | 0 | 0 |

Tests used different local supplier IDs, missing and incorrect mappings, an unrelated shared link, loss of acknowledgement after the first 100 committed, a PostgreSQL and worker restart and three concurrent workers. Row comparisons preserved shared links, BOMs, production settings, line assignments, stock receipts and historical orders. Further checks covered new products, amendments, withdrawal, deactivation and reactivation on the same ID, raw classification changes, reverse delivery, duplicate and altered events, wrong destination, ambiguous manufacturers, a raw-item collision and an unverified existing item. Genuine conflicts stayed visible. Correcting their underlying evidence allowed automatic retry. The application derives the post-deployment totals from actual signed source identities.

### Workspace performance and access

Measurements ran with Chromium 156 and isolated PostgreSQL 17.12 databases on the same host. Timing starts at the confirmed selection and ends at a usable authorized destination. Each row includes 10 administrator and 10 staff switches. Percentiles use nearest rank. Normal successful attempts are separate from the deliberately injected failures.

| Runtime and direction | Attempts | Successes | Failures | Median | 95th percentile |
| --- | ---: | ---: | ---: | ---: | ---: |
| Local HTTPS Gunicorn, Healthcare → Life | 20 | 20 | 0 | 365 ms | 579 ms |
| Local HTTPS Gunicorn, Life → Healthcare | 20 | 20 | 0 | 338 ms | 1,131 ms |
| Instrumented threaded WSGI, Healthcare → Life | 20 | 20 | 0 | 347 ms | 570 ms |
| Instrumented threaded WSGI, Life → Healthcare | 20 | 20 | 0 | 327 ms | 483 ms |

The local production profile used one Gunicorn gthread worker, four threads, secure cookies and two connections plus one overflow per workspace. Both directions finished within the three-second target under those conditions. A baseline 0324 administrator switch took 4,759 ms toward Life and 3,636 ms toward Healthcare. This baseline is a single observation per direction.

The instrumented run overlapped 62 background reconciliation cycles. Login submission to the chooser took 1,248 ms for the administrator and 1,263 ms for staff. Two initial Life SSO exchanges used 96 and 75 ms of server work, with 6 and 8 ms redirect gaps. The other 18 Life entries reused validated sessions. No duplicate Home load or repeated status probe was required.

| Overlapping median measurements | Healthcare → Life | Life → Healthcare |
| --- | ---: | ---: |
| Source preparation | 17.0 ms | 41.6 ms |
| Destination check | 29.0 ms | 13.2 ms |
| Session validation | 54.6 ms | 42.7 ms |
| Role and permission SQL | 9.3 ms | 9.1 ms |
| Connection acquisition | 0.2 ms | 0.1 ms |
| Template rendering | 6.8 ms | 7.8 ms |

Widget, notification count and shortcut requests ran outside workspace entry, with respective medians of 72.8, 64.0 and 63.9 ms. The controlled failures covered repeated clicks, a 503 with Return and Retry, cancellation, a stalled signed call through the 20-second timeout, mismatched identity, expired sessions, fresh SSO, access revocation before final rendering in both directions, mandatory password changes and unavailable optional assets and APIs. Both pools returned to zero checkouts. No idle transaction was left open. The HTTPS checks also covered Forgot Password, Back to Login, saving a changed password and opening Life.

### Packaging and limits

Both fresh Healthcare migration profiles and the independent Life history reached their expected heads. The paired 0324 upgrade passed the DigitalOcean migration gate with pairing required. Fresh empty installations reported the expected absence of peer records before setup. Source verification included migration hashes and the Life unit catalog, Python compilation, changed JavaScript syntax and Jinja parsing. A temporary Git staging check and Docker COPY and ignore-rule checks included the required assets.

The tests used isolated databases. No live business record, deployed service or customer credentials were accessed. Live DigitalOcean latency, the actual supplier backlog, external Microsoft sign-in and email delivery remain unverified. The Docker engine was unavailable, so no image build or remote deployment was performed. The existing Life Item Analysis position-table metadata warning appeared at startup outside these workflows. The regression checks above cover the named paths and do not establish that every unrelated ERP feature has been exercised.
