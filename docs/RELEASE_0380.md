# APEX GEN2 0380 · Warehouse Receipt batch corrections

Based on the complete APEX_0379_DigitalOcean.zip distribution. The change applies to Warehouse Receipt in both workspaces and to eligible incoming Sierra Life handovers received in Healthcare. Factory dispatches that already prohibit destination-side batch editing keep that restriction.

## Using Edit Batch

Open the shipment after Warehouse Arrival. Choose **Edit Batch** on an unreceived batch. Adjust the existing row or use **+ Add Batch**. The original row starts at its full quantity. Added rows may be removed. The summary stays visible while the rows scroll. Enter the actual quantities, dates and one reason, then select **Save Correction**. **Cancel** discards all changes in the popup.

The receipt uses whole units for each of these shipment paths. The correction keeps that unit and never converts quantities. The difference must be zero. A repeated batch number with the same two dates within the correction must be combined. One correction supports up to 100 rows for standard shipments and 500 for incoming handovers.

Review the corrected batches separately for good, damaged and missing quantities. Their outcomes and locations must be assigned to the actual split. Other rows keep their unsaved quantities, damage reasons and placement drafts. Receipt evidence bound to an earlier version must be reviewed again. Correction alone makes no inventory movement. **Confirm Receipt** remains the posting action.

If another operator has already saved changes, reopen the receipt to review the new batch identities and quantities. A stale save is rejected. After a connection interruption, check the saved batches before making another correction.

## Data and synchronization

- Healthcare international corrections use the existing locked manifest. Only the selected batch is retired. Each new batch has its own permanent reference and points to the selected source and its original Ready allocation. The existing Procurement correction scope is unchanged.
- Life keeps the first local identity and records each correction output in `receipt_batch_revisions`. Healthcare uses `incoming_batch_revisions` for incoming Life shipments. The tables use local BIGINT keys for the output, selected parent, original root and actor. Existing batches need no backfill.
- The original incoming record retains the unique Life source ID and its original source snapshot. New child records have their own Healthcare IDs. The signed receipt event resolves the original Life batch through the root for each child. Each receipt carries its own destination identity. No intercompany event is issued when saving a correction.
- The transaction rechecks the workspace grant, shipment or handover, receipt state, version, dates and quantities. It records the reason, timestamp, actor and full before and after details. Versions are read in one batch for the selected receipt. The popup does its arithmetic locally and adds no background requests.

## Local verification

The following checks used disposable PostgreSQL databases restored at the 0379 schema heads, synthetic shipments and authenticated Chromium sessions. The incoming cases started with paired, arrived handovers and exercised the signed receipt progress path.

| Check | Result |
| --- | --- |
| Split a 1,000 PCS batch into 600 and 400 beside a 200 PCS batch | Passed for Healthcare, Life and incoming shipments. The other ID and quantity stayed unchanged. |
| Add twice before reducing the original, remove an added row, cancel, reopen and type dates | Passed. The original 1,000 PCS returned after cancellation. |
| Totals 999 and 1,001, blank reason, duplicate rows, bad dates, fractional, zero, negative and oversized quantities | Blocked. The editor showed a one-unit shortage or excess. Direct requests failed validation. |
| Single edit, then split and split a child again | Passed. Original evidence and links remained traceable. |
| Other batch draft with 188 good, 8 damaged, 4 missing and 44 allocated | Preserved all four values and the damage reason in all three paths. |
| Concurrent requests with the same version, replay and double-click | One save and one HTTP 409 conflict for simultaneous writes. Replay produced no extra rows. Two button activations produced one POST. |
| Administrator, scoped editor and view-only access | Authorized corrections succeeded. Both view-only accounts received HTTP 403 for direct correction attempts, including the incoming route. |
| Forced audit insert failure | The transaction rolled back all three paths. The batch identities, quantities and version matched the prior state. |
| Receipt with 1,200 units across five resulting rows | Each path recorded 1,190 good units placed across two locations, 7 damaged and 3 missing. Database checks matched per-receipt balances and five history rows. Retry produced no duplicate posting. |
| Partial incoming receipt | The first 75 units remained pending allocation. Editing the partially received batch was blocked. Its untouched sibling could be split. Subsequent signed acknowledgements totaled exactly 1,000 and 200 against the two Life source batches. |
| Upgrade and compatibility | The paired PRE_DEPLOY job applied one additive revision per workspace. The 0379 combined application returned HTTP 200 from /readyz against the upgraded pair. |

The browser checks covered a 1,366-pixel desktop viewport and emulated phone layouts at 320 and 390 pixels, including light and dark views. On narrow screens, the shipment heading wraps below the navigation controls to keep batch actions reachable. No live DigitalOcean cutover, production data, physical phone, external email or live OneDrive transfer was used. Receipt confirmations in these checks used the optional attachment policy.

## Deployment and rollback

1. Keep the existing Stage 2 App Spec, database attachments, instance identities, encrypted bindings and stable keys. The package retains `deploy/app.yaml`. No replacement App Spec upload is needed.
2. Run the existing paired PRE_DEPLOY job with `APEX_AUTO_MIGRATE=true` only in that job. The Healthcare local and cloud histories have the same new revision `20261227_0380_batches`. Life advances to `life_0054_batches`. Both add a history table and an index. No shipment or ledger data is rewritten.
3. Keep web startup read-only. Wait for the paired readiness check and verify the 0380 response header, /healthz and /readyz. Let prior containers drain before using the new split controls. Reopen older Warehouse Receipt tabs to load the updated editor.
4. If the gate fails, keep the last healthy release serving and retry the gate after fixing the failure. Retain both new tables and all audit history for a code rollback. If rolling back after entering corrections, defer further editing or posting of affected split receipts until a lineage-aware release is serving. Build 0379 cannot resolve the new incoming child links for signed reporting. Never reverse postings, stamp revisions or recreate batches as part of a code rollback.

