# APEX GEN2 0362 · Healthcare Item Master Excel updates

This release builds on the complete 0361 DigitalOcean package. It changes the Excel workflow under Sierra Healthcare → Master Data → Item Master. The Sierra Life application, BOM editor, BOM upload and migration history are unchanged.

## Working with the upload

1. Download the template, use a supported older template or start from an Items export. Keep codes as text to preserve leading zeros. A sheet with only Item Code and Stock UOM is enough for a unit update.
2. For a new item, leave Item ID blank and supply Item Code, NUPCO Code, Item Name, Supplier and Item Type. A new raw material starts with a blank stock unit unless supplied. Other new items default to PCS.
3. For an existing item, supply its exported Item ID or a code that still belongs to it. To change both codes together, supply the exported Item ID. Two unused codes with no reference describe a new item if the remaining required fields are present. Names never select an existing item. Omitted and blank fields keep their current values.
4. Review the four result counts and changes. Use Show rows to inspect a single group. Confirmation includes all New and Updated rows across the entire preview, even when filtered. Rejected — No changes and Errors are skipped. Fix errors in Excel and upload those rows again.
5. Enter a reason for edits and check each required Stock UOM confirmation. An active Item Master Edit grant is required. Staff restrictions still apply. Use a fresh upload if the preview expires, the instance is replaced or records change after comparison.

## Units and transaction safety

Stock UOM and Factory Order UOM are independent. The importer resolves typed units and catalogue codes against the existing catalogue. The exact symbols mg and Mg have different meanings. Excel cannot restore leading zeros that have already been discarded from an unformatted number.

A first assignment to an unlabelled item keeps the recorded number unchanged. Any pending raw transfer lines acquiring that unit are identified in review. A different existing transfer or historical snapshot unit blocks first assignment. Confirmed corrections and eligible historical items require explicit review. Corrections are prospective and leave saved transaction units in place. Stock awaiting placement, physical stock, commitments, incompatible links and history without a reliable unit can block a correction. The importer reports the reason and familiar metric conversion factors where applicable. Use the relevant operational review process for those balances. This upload never converts existing quantities or changes inventory movements.

The server binds each preview to its user, permanent identities, proposed values, current records and relevant stock evidence. Confirmation reloads and locks affected records. A stale result or posting failure aborts the save. Only new items receive references. The transaction records each change and its reason. Existing signed background synchronization processes the committed changes. Sierra Life retains its own local identities, established manufacturing units, production settings and BOM history.

## Deployment and rollback

Retain the existing Stage 2 configuration, service names, capacity, private database bindings and signing keys. The bundled deploy/app.yaml contains the maintained DigitalOcean configuration. Keep private settings in App Platform. No new environment setting or manual approval marker is required.

The existing PRE_DEPLOY job applies Healthcare revision 20261222_0362_units after 20261220_0354_qty. Both Healthcare migration profiles include the same source. The job checks the previous stock guard before installing the reviewed change. The new table binds each correction or preservation of an omitted unit to one transaction, actor and item. The original guard still rejects unreviewed changes to confirmed units. Readiness verifies the installed guard. A mismatched predecessor or database pairing must be investigated before rollout.

Keep APEX_AUTO_MIGRATE enabled only for the migration job. Verify the job and both database contracts, then check /healthz and /readyz. The candidate should return HTTP 200 with X-APEX-Rollout equal to 0362 on /readyz. For a code rollback use the complete 0361 web release and retain the upgraded databases, signing keys and review evidence. Reopen the Excel preview after a release change. Never force the migration revision.

## Local verification on 22 December 2026

| Check | Observed result |
| --- | --- |
| Six-row workbook on restored PostgreSQL test databases | One new item, three updates, one no-change rejection and one code conflict. Only one new item reference was issued. The untouched and conflicting records retained their original values. |
| Blank-to-kg assignment | The unlabelled 5,000-unit receipt retained its quantity and its original snapshot. The item became confirmed in kg. |
| Repeat submission and export | An identical workbook yielded five no-change rows and the same conflict. A full 18-item export returned 18 unchanged rows. No second version or duplicate was created. |
| Identity and validation | Tested both codes changed with Item ID, a code change by NUPCO, unknown references, split ownership, duplicate targets, a legacy sheet, numeric zero masks, invalid type, supplier, formulas and units. A type change retained an omitted stock unit, including a blank one. |
| Unit review | Missing confirmation was rejected. Explicit corrections with zero balance and preserved historical snapshots succeeded. A 5,000 kg balance blocked relabelling. Direct unreviewed SQL against a confirmed item failed. |
| Permissions and screens | Local Flask requests used test identities with real access checks. View-only upload, another editor's preview, missing CSRF, missing reason, missing unit review and a restricted item name were denied. An editor updated both codes and a supplier. A 55-row preview split into 50 and 5. Headless Chromium rendered the upload and preview and filtered to the two errors with local application assets. |
| Concurrency and rollback | Two simultaneous confirmations of a create and two of an edit each produced one successful save. A stale second row blocked the entire save. An injected audit failure rolled back item, reference, audit and synchronization changes. |
| Signed synchronization | The local signed transport delivered raw material, supplier and eligible finished product changes. Existing Life IDs, approved recipes, entries, quantities, line, content and order unit remained intact. The next worker pass produced no repeat transmission. |
| Migration and release checks | The paired upgrade ran on the local profile and a repeat found no pending changes. Both read-only startup gates passed. Build 0362 returned 200 on /healthz and twice on /readyz. Build 0361 then returned 200 on /readyz against the same upgraded databases. Both Healthcare profiles contain identical stock guard migrations. An incorrectly named test database was refused. The App Spec passed the local doctl schema check and APEX configuration check. |

These tests used isolated synthetic data and a local browser harness. Verification covered local transactions, both source profiles and App Spec validation. Live DigitalOcean cutover, customer databases, production traffic and desktop Excel were outside this rehearsal.
