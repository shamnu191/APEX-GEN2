# APEX GEN2 0363 · Stock UOM entry corrections

This complete release continues from 0362. It changes the way authorized Sierra Healthcare Item Master editors confirm an incorrect stock label. Installing the release does not update any item.

## Correct one item or a workbook

- In **Sierra Healthcare → Master Data → Item Master**, open an item, enable editing, select the correct Stock UOM and save. Review the item, both labels and the impact visible to your account. **Cancel** leaves the database unchanged. **Confirm & Save** applies the correction. The editor supplies the audit reason automatically for a unit-only change. Other edits retain their normal requirements.
- In the existing Item Master Excel upload, supply an Item ID or another supported exact identifier and the intended Stock UOM. A blank UOM retains the current value. Review the old and new labels in the changes column. One confirmation applies all valid changes across every page of the preview. Errors and unchanged rows are skipped. A change to the reviewed state requires a fresh comparison.
- Choose **kg (kilogram, KGM)** for mass. **kg/s (kilogram per second, KGS)** denotes a flow rate. Confirm only when the quantities are already expressed in the intended unit. For example, 5,000 entered in kilograms with the wrong label becomes 5,000 kg. If a number or value must change, cancel. The editor cannot convert a rate to a mass or rescale quantities.

## Data and access

The manual and Excel paths use the same label resolution, review evidence and database guard. The manual confirmation expires after 15 minutes and is bound to the signed-in editor, item version, chosen unit, access scope and reviewed evidence. Excel comparisons are user-bound, signed and rechecked under the existing import lock. Reopen the item or re-upload an uncommitted 0362 preview after switching builds.

In the same Healthcare transaction, the application locks the affected master rows, revalidates the authorized edit and current evidence, and records an exact review in `item_stock_unit_reviews`. The existing guard consumes it once. The review includes old and new units, actor, timestamps, origin, affected link IDs, counts, stock summary and prior unit groupings. The automatic reason is “Stock UOM entry error corrected by user confirmation”. The review stores linked record IDs on the server. The confirmation shows only permitted summaries.

Inventory, open purchase quantities, placement and current workflow views use the corrected stock label. Eligibility checks that compare two different unit codes require an unbroken history of confirmed corrections for the same item. A prior unrelated unit change cannot establish that relationship. No historical receipt, order, invoice, stock movement, hold, Factory Order UOM or recipe is rewritten by the correction.

The existing transactional dirty queue and signed catalog deliver applicable raw changes after commit. The Life inbox keeps the previous labels for the exact peer, source item and source revision. Active raw requests can display the new label without changing the saved request or its quantities. Each workspace retains its own database, transaction and local identities. A configured Life manufacturing unit remains independent. If its dimension is incompatible with the corrected source, the existing transfer check still prevents an unsafe conversion. This release does not repair or merge unrelated Finished Products identity conflicts.

## DigitalOcean rollout

Continue the existing Stage 2 deployment. Preserve the live service, capacity, domains, secrets, sessions and both PostgreSQL bindings. The maintained App Spec is in `deploy/app.yaml`. Keep private configuration in App Platform. No new YAML upload, migration revision, approval marker, bulk correction or stock backfill is needed for a normal 0362 upgrade.

1. Run the existing PRE_DEPLOY job with migration enabled only in the job. Keep the Healthcare and Life histories and pairing checks intact.
2. Start the web service with migrations disabled. Verify HTTP 200 on `/healthz` and `/readyz` and the value `0363` for `X-APEX-Rollout` on readiness. Allow the previous instances to drain before using the new confirmation UI.
3. For code rollback, redeploy 0362 with the same settings and schema. Committed corrections and audit rows remain. Older screens can display the original snapshot and apply the earlier eligibility rules. Returning to the old code does not reverse any business data.

## Local verification · 22 December 2026

The application ran against an isolated restore of a synthetic 0362 PostgreSQL 17 database pair. The tests used two independent sessions, real database guards, Flask requests with local test identities, the signed local intercompany transport and Chromium for the interactive paths.

| Check | Observed result |
| --- | --- |
| Manual save and cancel | Chromium opened the single confirmation. Cancel left KGS in place. Confirm & Save applied KGM. No typed reason was needed for the label alone. |
| Excel | Two corrections saved together. Chromium also submitted the upload and confirmation. A blank UOM, an equivalent unit, a repeated export and an invalid unit produced no unintended changes. A mixed edit retained its reason requirement. The downloaded template and selector distinguished kg from kg/s. |
| Existing stock and orders | Each linked test used an open order and another order for 8,000 linked to an inventory receipt for 5,000. The original order and receipt kept KGS. Both open PO detail responses showed kg. Stock stayed at 5,000 with 300 held and 4,700 available. The ASN stock selection returned the same 4,700. |
| Subsequent receipts | The inventory receipt service posted a further 200 on each of the manual and Excel test items. Both new receipts recorded KGM. The old receipt and hold remained unchanged. |
| Financial history | A linked invoice line retained 125 units at 15.500 and a line value of 1,937.500. Both the header and full line compared unchanged. |
| Access and state | A view-only profile received HTTP 403. An Item Master editor with restricted access could correct the unit without seeing inventory or PO totals. Another user's token, a changed target, a stale PO review, direct unreviewed writes, conversion requests and replays were rejected. |
| Atomicity | Two concurrent confirmations produced one save. A simulated failure after flushing two Excel edits rolled back both edits, their reviews and queued work. The clean run produced nine applied reviews for nine corrected items. |
| Signed material updates | The source unit and previous-label evidence reached Life. Existing local IDs, manufacturing units, BOMs, signed raw requests and stock stayed intact. Active and partially fulfilled projections recognized the reviewed label. An unrelated unit and an incompatible rate-to-mass conversion stayed blocked. |

The local PRE_DEPLOY job verified the pair with no pending schema changes. The 0363 process returned HTTP 200 for liveness and for two readiness requests with rollout 0363. A read-only startup of 0362 against the same pair returned HTTP 200 with rollout 0362. The maintained App Spec passed the local doctl schema validator and the application configuration checks. The four changed JavaScript files passed Node syntax checks.

No production database, private App Platform settings or live traffic were used. The checks do not establish a live cutover, physical inventory correctness, or full coverage of every downstream document, browser and role.
