# APEX GEN2 0397

This release continues APEX_0396_DigitalOcean_CMDOR. The 0397 instructions below supersede the 0396 Excel restriction.

## ASN Booking Request

In Sierra Healthcare, open Operations → ASN Booking Request and choose a request in All, Pending or Completed. **Download Excel** is available with View access. On editable requests it sits immediately before Submit Response. A completed response stays read-only.

The Batches sheet starts at row 9. Each unallocated line shows the PO, line, 10:00 and original requested quantity. A saved allocation replaces that row with its actual quantities per receipt. Multiple locations from one receipt combine on that line. Different receipts remain separate even when the batch text is identical. The GL reference requires an exact, authorized match. Invoice Number, Delivery Date, Pallets and ASN Number remain empty for manual entry.

Download uses the open request and its saved selections. An unconfirmed change inside the picker is excluded. The download does not save drafts, generate letters, submit responses, change stock or send notifications. Keep the tab open to retain an unfinished response. The normal live checks still run when saving or submitting.

Submitted answers now retain the selected PO lines and original source quantities, identifiers, dates and verified letter links for each cycle. Earlier completed responses use their own saved line results and traceable booking sources at the time of response. Where a historical allocation cannot be established or displayed within the reader’s scope, the line keeps its requested quantity and its unavailable details remain blank. A later cycle cannot supply missing data.

Pending and Completed detail tables now end each row with a single grid line across all six cells. The phone card layout is unchanged.

## Resizing in both workspaces

Drag the divider or use the keyboard arrows. Double-click the grip to clear just this split’s preference. Escape or cancelling a gesture restores the starting width. Existing local settings keep their user, workspace, screen and layout keys.

In 0396, layout refresh called the same cancellation path as Escape and released pointer capture. Card reflow and redundant class changes from the scroll layout could trigger this mid-drag. A 470 px pane moved to 500 px, returned to 470 px during refresh and ignored the following move. The controller now defers measurement until the gesture ends and saves a changed width once. The outer grid sizes the visible panes independently of card fields. No request or server preference write is needed.

## Deployment and rollback

Use the current DigitalOcean App Spec and paired PRE_DEPLOY job. Keep the existing database bindings, signing keys and session settings. The additive Healthcare revision 20261231_0397_asn_evidence follows 20261231_0396_asn_letters in both migration profiles. It creates delivery_asn_response_evidence with BIGINT identities and relationships and a unique index by task, line and allocation source. No historical backfill or stock change runs. Life has no new revision. The two workspaces retain separate PostgreSQL sessions, histories and permissions. Signed intercompany processing is unchanged.

Require the paired checks and /readyz before cutover. After deployment check one pending request and a completed cycle with an authorized account. For code rollback use the verified 0396 release with the additive table intact. Keep the migration history in place. Responses saved by 0396 use the earlier history path on return to 0397.

## Local verification

- Migrated a disposable pair of PostgreSQL databases from 0396. Both workspace identities and schema checks passed. The 0396 paired read-only check also passed on the advanced database pair.
- Five unallocated lines yielded five rows. A 60/40 split, a second allocation of 100 and three untouched lines yielded six rows. Only the first two held the GL. Repeated downloads produced identical data. Tested repeated line numbers across POs, identical lot labels on distinct receipts, absent dates, a closed PO and zero current stock, and a 227-line request.
- Checked mixed actions, ASN Already Taken, earlier answer records, release and delivery after submission, and a reopened cycle. Verified rollback on injected failure, one successful response in a simultaneous submission test, and unchanged booking, inventory, letter, notification and audit counts for read-only downloads.
- Exercised authorized, view-only and denied access, foreign IDs and stale requests. Browser tests used headless Chromium and emulated mobile input with a local Flask request harness, test users and isolated data. Inspected light and dark tables, single rows, multiple rows, wrapped text, multiline reasons and the final edge. Checked pending and completed downloads without enabling editing.
- Tested rendered Sales PO, Invoicing, Inventory, ASN Booking, delivery request, Tasks, ASN Booking Request and Life layouts. Used synthetic 1, 3 and 12 card sets with 1, 3 and 6 fields. The pane and grip followed 470 → 500 → 540 → 433 → 540 px during refresh. Verified card replacement, selection, helper elements, saved card percentages, cancellation, restoration, reset, keyboard and touch input. No network requests occurred during the measured drag sequences.
- Verified the supplied master, Excel time and date types, text identifiers, blank cells, filter range, frozen panes and validation ranges. LibreOffice Calc reopened and resaved the 5, 6, 4 and 227 row exports with the same data in B through M.

### Measurements

Seven warm local runs per case over the same synthetic data with 537 queue entries. Times are median elapsed and process CPU milliseconds in the Flask harness. SQL counts include local user loading. Network and rendering time are excluded.

| Operation | 0396 SQL | 0397 SQL | 0396 elapsed / CPU | 0397 elapsed / CPU |
| --- | ---: | ---: | ---: | ---: |
| All queue | 8 | 8 | 12.51 / 7.53 | 13.57 / 8.40 |
| Pending details | 8 | 8 | 13.26 / 9.64 | 12.09 / 8.60 |
| Completed details | 9 | 9 | 12.92 / 8.75 | 11.84 / 8.25 |
| One selected line | 16 | 9 | 82.57 / 50.74 | 18.08 / 14.09 |
| Two selected lines | 16 | 9 | 86.13 / 53.61 | 18.39 / 14.02 |
| Five unallocated lines | — | 8 | Rejected | 14.08 / 10.65 |
| 227 unallocated lines | — | 8 | Rejected | 26.69 / 21.49 |
| Earlier completed response | — | 11 | Unavailable | 16.14 / 11.67 |

Peak process RSS in the comparison was 317,296 KiB for 0396 and 313,188 KiB for 0397. Queue SQL was unchanged. The small queue timing difference is specific to these runs. PostgreSQL EXPLAIN ANALYZE used the new task index for the snapshot lookup and existing line and booking indexes. The seven sampled export lookups took 0.009–0.209 ms each in PostgreSQL. Small location tables also used sequential scans. The workbook is formatted after the read transaction ends.

These tests used synthetic records. Microsoft Excel desktop, physical handsets, production data and a live DigitalOcean rollout were not available for verification.
