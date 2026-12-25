# APEX GEN2 0374

This release builds on APEX_0373_DigitalOcean.zip. It changes expired stock imports and Warehouse request highlighting in Sierra Healthcare, and stock adjustment approval in both workspaces.

## Using the changes

- In Healthcare, open Inventory → Expired Stock. Upload Excel and Download Template require both Expired Stock access and the existing Inventory upload permission. Both screens generate the same Inventory_Upload_Template.xlsx. The shared workbook checks date order and allows entry of past or future expiry dates. Each posting route applies its own date rules. Expired Stock requires MFG before EXP and EXP strictly before the current Saudi business date. Normal Inventory still requires future expiry.
- Review every flagged row before confirming. A matching item, batch, manufacturing date, expiry date and location in the workbook or existing receipt history blocks the import, even if the quantity differs. Check the referenced receipt before preparing a new file. No partial workbook posts. A confirmed receipt enters Pending to Clear without a customer return or automatic clearance. A repeat confirmation of the same preview by its owner acknowledges the previous posting.
- In either workspace, authorized reviewers open Approve immediately above the Stock Adjustment list. Select All uses the pending requests in scope when the dialog opened, across every page. Reopen to include newer requests. Requests are reviewed and committed independently. All locations on one request post together. A changed or unavailable request stays unposted by this review. Use individual review for fresh balances. If interrupted, reopen the list and check the recorded outcomes before continuing.
- Warehouse Delivery Requests use a blue dot, bolder number and tinted background for unread requests. An intentional open clears the marker for that user once matching details display. Read state has no effect on approvals or Action Required. Existing Warehouse history remains unhighlighted. The first Warehouse arrival is determined from approval history or creation for requests without an approval stage.

## Deployment and rollback

Use the existing DigitalOcean Stage 2 App Spec, paired PRE_DEPLOY job, database bindings and runtime settings. Preserve the service, domains, credentials, signing keys, sessions and OneDrive settings. No new environment setting or manual SQL is required. Use the existing destination configuration as documented in DIGITALOCEAN_DEPLOY.md.

The paired job checks both databases. Healthcare revision 20261225_0374_warehouse follows 20261224_0373_evidence. It adds the import token ledger, per-user request reads and a single installation timestamp for the start of unread tracking. No business rows are rewritten. Sierra Life keeps its 0373 schema and independent migration history. Wait for readiness before routing traffic. For code rollback, deploy 0373 with unchanged database and environment bindings. Leave the additional tables and migration histories intact. Do not downgrade or stamp either database.

## Local verification

Checks used disposable PostgreSQL databases, synthetic records, authenticated sessions and Chromium.

- Compared both templates including sheet values, layout, formulas and dropdown validation. A 33 + 20 split produced one 53-unit receipt, two positions, one stock activity and one receipt audit. Expired quantities had zero availability and no eligible Transfer Out locations. A future-dated normal receipt still posted. Mixed valid, expiry-today, future expiry and invalid date-order rows posted nothing. Confirming across import routes or user accounts failed. Different date pairs on the same batch remained separate.
- Raced two transactions on one preview and then two independent previews of the same stock. Each race posted a single receipt. A forced overlapping HTTP submission also encountered the existing worker capacity guard on the extra request. The form suppresses duplicate submission. Previously posted positions were flagged on re-upload.
- In both workspaces, verified individual approval, two-location balances of 100 and 50 becoming 80 and 55, simultaneous decisions by two administrators, replay and stale balance rejection. Manual selections persisted across pages. The Select All case started with 12 pending requests in each workspace. One was deselected, 10 were approved and one stale request was skipped. Both remaining requests stayed pending. View-only accounts could not approve.
- Checked PO, Celiac and Private requests, historical exclusions, independent users, fresh sessions, automatic first display, intentional selection of that same card, filtering, failed preview and retry. Verified full details navigation from the preview and the table View Request action. Opening an already read card did not add another read.
- Ran the 0374 paired migration from a 0373 test pair, checked the 0373 read-only compatibility gate on the upgraded pair and verified local health and readiness responses. Live DigitalOcean cutover, production traffic, real customer records and remote OneDrive operations were outside these local checks.

