# APEX GEN2 0218 — Expired Inventory and ASN Staff Access

This is the complete local application continued from `APEX_0217_Inventory_Holding_Corrections_Complete.zip`. Use this guide for this release; earlier guides and reports are retained as release history. Nothing was deployed.

## Local update

1. Stop your local APEX processes and extract this ZIP into a new folder. Retain your usual database backup and existing user/upload files.
2. Copy your existing local configuration into the extracted application. Continue using your existing virtual environment or the normal `SETUP_APEX.bat` / `requirements.txt` process. This release adds no runtime dependency.
3. Keep the two independent PostgreSQL business databases: Healthcare `DATABASE_URL` → `defaultdb`; Life `SIERRA_LIFE_DATABASE_URL` → `apex_sierra_life`. Do not rename, merge or recreate them. No real credentials, signing keys or database contents are supplied.
4. **0218 has no new migration.** If your local database is already current at 0217, no migration apply is needed. Verify the retained source and current Healthcare state from the extracted `APEX_GEN2` directory:

```bat
.venv\Scripts\python.exe -m apex_runtime.migration_integrity
.venv\Scripts\python.exe tools\database.py healthcare status
.venv\Scripts\python.exe tools\database.py healthcare verify
```

The Healthcare head remains `20261124_0217_inplace_holds`; the independent Life head remains `life_0011_proposal_terms`. If your local database is older, use the existing preview/review/apply instructions in `START_HERE_0217.md` for the pending Healthcare chain. No new Life migration is introduced by this update. Then start normally:

```bat
RUN_APEX.bat
```

## What changes

- **Normal Inventory:** Physical On Hand, Available, location totals, batch expansions, stock exports and current-stock analytics exclude batches whose EXP is earlier than the current business date. A batch expiring today remains current. Item Analysis still lists an expired-only Item with zero operational stock.
- **Expired Stock:** the actual expired quantities, exact lots and original physical locations remain visible here. The default filter stays **All**, with Pending to Clear and Cleared from Warehouse available. Expiry itself posts no movement. Authorized physical clearance and its history remain necessary.
- **Holdings and commitments:** expiry does not cancel or release a manual Holding or existing Booking. Their source ownership remains traceable. The Item Booked/Hold Report separates expired held commitments from its current Held Stock counter. Warehouse/Operations manual Holdings remain indefinite; the separate three-day Sales response workflow is preserved.
- **ASN entry:** an active authorized Staff user can look up and book eligible Active PO lines across Areas without a Salesman/Supervisor profile. PO and line numbers remain text, including leading zeros. Missing PO, missing line, inactive PO and insufficient quantity have specific errors.
- **ASN quantity:** creation uses canonical PO remaining quantity, even before physical stock is allocated. Area and Type are read from the PO line and are not additional required ASN inputs. Manual and Excel creation share the same permission and validation services.
- **Sales viewing:** a multi-area ASN remains one parent. Restricted Sales users see only their authorized lines, references and quantities in the ASN preview, Delivery Schedule and exports.

## Existing permissions

In User Management, assign the existing permission keys appropriate to the person's work:

| Action | Required existing permission |
|---|---|
| Open ASN Booking | `operations_asn` View and active Healthcare access |
| Look up PO/Line and create ASN | `asn_create` Edit |
| Download template, preview and apply ASN Excel | Both `asn_create` Edit and `asn_upload` Edit |
| Allocate batches | `asn_allocate` Edit |
| Change date or status | `asn_date` / `asn_status` Edit, as applicable |
| Cancel/reject | `asn_cancel` Edit |
| Complete delivery | Existing `asn_deliver`, Delivery Schedule and authorized Transfer Out permissions/evidence |

This release grants no permissions and changes no user roles or Sales assignments. Basic Staff or Sales viewing access alone is insufficient to create or allocate an ASN. Explicit ASN creation rights authorize the cross-area entry workflow; a Sales date/status grant alone does not widen their viewing scope.

## Allocate after creating ASN

Select the ASN card, use **Open ASN Booking** in the right preview, then use **Allocate Stock** for the appropriate line. The existing detail workflow shows Booked, Allocated and Remaining to Allocate and supports multiple eligible FEFO batches/locations. This update preserves that workflow; it does not add an inline allocator to the queue preview.

## Verification

Actual selected latest results: **464 passed, 7 reproduced pre-existing legacy reset failures, 10 existing skips, 0 errors** across 481 distinct cases. All **37 new 0218 tests passed**, including four native Chromium flows. Read `IMPLEMENTATION_REPORT_0218.md` and `docs/verification_0218/TEST_RESULTS.md` for exact scope, evidence and limitations.

Local development only. Existing DigitalOcean-compatible configuration is retained; nothing was deployed.
