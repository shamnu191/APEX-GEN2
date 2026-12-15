# APEX GEN2 0324

## Deployment

This package continues APEX 0323 Finished Products and Dispatch Repair. Run the normal migration job once, with the existing private environment and pairing. Healthcare uses `DATABASE_URL` for `defaultdb`. Life uses `SIERRA_LIFE_DATABASE_URL` for `apex_sierra_life`. The two migration histories, sessions and stock ledgers remain independent.

| History | Final revision | Change from 0323 |
| --- | --- | --- |
| Healthcare local or cloud | `20261214_0323_dispatch` | No new migration |
| Sierra Life | `life_0040_item_line_refs` | Apply `life_0039_qa_approval` and then `life_0040_item_line_refs` |

The new Life revisions create QA approval, quantity and consumption records with change tracking, and backfill the original PO line and immutable item reference for existing factory work. A schedule descendant inherits the original reference. Production-line grouping and historical identifiers remain separate. The regular signed worker publishes eligible historical references in small groups and suppresses unchanged snapshots. Allow this worker to process its backlog. Incomplete mappings need reconciliation against the original peer identities. Do not recreate the order or repeat a receipt, release or placement.

## Daily use

- **Receiving** uses the shared receipt interface. Review saved quantities and the receipt reference in history. Completed dispatch links open their receipt evidence. Partial receipts display outstanding lots and balances. A lost response triggers a check against the original submission. Only the unallocated good balance enters Pending Allocation.
- **Shipments** pairs each supplier response reference with its own PO. Missing references display a dash. Search, tracking, receipt previews and shipment workbooks use the same association.
- **Procurement** generates Healthcare PO numbers at creation. Existing references survive amendments and reissue. A Life parent has its own number and retains the Healthcare number as Customer PO Reference. Search the Life item reference to locate the line.
- **Open Orders** separates the current order total from Ordered, Under Production, Under Quarantine and Produced. Ordered is the remaining unstarted balance. Released quantities stay Produced after placement or shipment. Gross output, exceptions, signed deliveries and receipts are retained in details. Active production takes precedence on a mixed card, then quarantine. A partial release alone shows Partially Produced until all active lines are produced.
- **Factory delivery requests** are paused only for new Healthcare Procurement submissions. Existing requests remain readable and the signed delivery and recovery paths continue. The Healthcare Operations customer delivery workflow remains separate. In Life use Warehouse for dispatch. Factory Finished Products remains informational.
- **Production and QA** allow assigned order-confirmation staff to book eligible schedules in scope. Booking does not grant production, QA or dispatch access. Quarantine Edit authorizes Confirm Release and the separate Release to Inventory. QA approval alone moves zero stock. Existing unreleased balances without approval must await QA. Only Warehouse places released goods. Protected SL-QUARANTINE locations are excluded.
- **Exports** provide full and filtered UTF-8 CSV downloads with a BOM and formula protection. Choose Sales Orders at line level or a single invoice dataset. The invoice register, lines, cancellation history, remarks, status history and payments use separate downloads. The older regular report links serve CSV. For spreadsheet software that guesses numeric types, import identifier columns as text to retain leading zeros and long numeric references.

## Verification on isolated PostgreSQL 17 databases

- Clean Healthcare cloud and local installations with separate Life histories passed. Cloud installed 209 Healthcare revisions, local installed 208 and Life installed 40. An upgrade from 0323 with a pre-existing signed three-item PO preserved permanent IDs and published its item references. The strict paired pre-deploy check passed. The two source profiles validated all 639 reviewed files. Existing migration hashes were retained.
- Concurrent creation used ten submissions with five distinct keys. Five POs were created, an occupied number was skipped and repeated keys returned the same identities. Manual numbers were refused. Direct factory request creation returned HTTP 410 to an authorized stale client.
- A signed amendment added a repeated item as a new line. All four original items shared one production line and had four distinct suffixes. A signed acknowledgement retry retained one parent. An approved split into two dates produced five schedule-level lines with four item references. Signed projections were checked for stale revisions, mixed units, partial release, duplicate events and bad signatures.
- Assigned and read-only users were tested on a two-line order, including direct picker requests, mixed-scope denial and assignment revocation. Chromium exercised booking, QA, allocation, receipts and downloads. Tests covered failed checks, retests, holds, expiry, partial rejection, stale decisions, opening balances, concurrent retries, protected warehouse submissions and partial placement.
- One signed round trip started and completed 100 units, approved 60 and released 40. The approval left all 100 in quarantine. After release there were 40 pending QA, 20 approved and 40 pending placement. Placement made 40 available. Dispatch of 20 left 20 ready. Healthcare saved 20 good units with 8 placed and 12 pending. The signed acknowledgement returned 20 received to Life. Duplicate confirmations reused the committed records.
- Additional receipt tests covered 100 good units with 40 placed and 60 pending, zero and full allocation, partial and damaged receipts, concurrent retries and lost responses. Completed links, refresh and the final line were checked in Chromium. Three linked POs, two supplier references and a missing response produced one shipment with the original quantity in search and export.
- CSV verification compared the signed-in register and detail exports with PostgreSQL. Issued and effective totals were SAR 2,044,440.000 and SAR 2,044,425.803 across 1,801 active invoices. A date filter matched 623 invoices with 48,440 lines and totals of SAR 1,375,453.800 and SAR 1,375,439.603. Restricted users, hidden financial columns, mixed-PO exclusions, active and cancelled scopes, six datasets, audit entries, Arabic, a 40,000-character remark, quoting, formula prefixes and BIGINT identifiers were checked.

| Warm local export | First byte | Elapsed | Peak process RSS |
| --- | ---: | ---: | ---: |
| 72,000 active invoice lines | 16.7 ms | 5.104 s | 313.61 MiB |
| 1,801 register rows | 17.7 ms | 2.707 s | 333.08 MiB |
| 48,440 filtered lines | 13.8 ms | 2.848 s | 301.94 MiB |
| 36,000 lines on one invoice | 25.3 ms | 2.490 s | 333.21 MiB |

First byte measures delivery of the BOM and header to a local WSGI client. Peak RSS includes the warmed application and test client. Sampling ran about every 10 ms and on output chunks. The full line export started at 313.48 MiB RSS. DigitalOcean network and proxy latency will vary.

## Scope and limitations

The checks used synthetic data and isolated identities. Life permission cases used test principals. No customer database, live deployment, Microsoft OAuth provider or external email delivery was used. Git staging and Docker build-context rules were checked against the packaged files, including the Life UOM catalog. A Docker engine was unavailable for building a live container. Unrelated modules were not exhaustively retested.

Two existing diagnostics were observed. The Life Item Analysis expanded-position table lacks customization metadata. A view-only invoice account received HTTP 403 on background preference saving. Neither prevented the tested downloads or transactions. Access rules for saving preferences were left in place.
