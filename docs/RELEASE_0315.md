# APEX GEN2 0315 — Factory pending placement visibility

This is a targeted follow-up to Build 0314. It does not adjust stock ownership, totals, physical moves, or migrations.

## Cause

The new Quality release positions used an internal `UNALLOCATED` location in the protected Quarantine namespace. It was displayed in Inventory as `SL-QUARANTINE - Unallocated`. In parallel, the Factory Pending Allocation queue reused production-line and customer-order visibility, so warehouse users with independent Pending Allocation rights could not see the factory release.

## Correction

- The Pending Allocation read query matches managed factory receipt lineage without imposing production-line scope. Access to the queue remains controlled by the `pending_allocation` module permission.
- The detail placement action checks the same warehouse permission and verifies the exact factory lot, batch, FG receipt and cumulative release quantities. Stock movement remains in the existing transaction, with strict location eligibility and replay-token checks.
- Protected interim stock positions display as `Pending Allocation (Quality Released)` rather than a physical warehouse location. Inventory includes a Pending Allocation link for any unplaced factory batch, including partial releases.
- Original Quarantine quantity, previously physically placed stock and any historical transfer and audit records remain unchanged; no duplicate receipt is created.

## Deploy and verify

1. Apply through the normal 0314 updater / DigitalOcean deploy pipeline. No new Alembic migration is introduced.
2. Sign in as a Sierra Life user with Warehouse → Pending Allocation **View/Edit** access.
3. Open Warehouse → Pending Allocation; set Source to **Factory Quality Release** (or All Sources) and clear any old filters.
4. Find the FGR receipt or corresponding batch, select Place, and choose an active physical warehouse location.
5. Confirm the pending quantity decreases while physical stock increases by the same amount. Verify no second Inventory receipt is created.
6. For partial Quarantine releases, confirm that unreleased quantities stay in Quarantine and only released-but-unplaced stock appears in Pending Allocation.
7. Verify an unauthorized user cannot view/allocate the queue; Production-line visibility rules elsewhere remain unchanged.

The source and template changes passed Python syntax and Jinja parsing checks. Live database verification is not available in the model environment.
