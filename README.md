# APEX GEN2 0240

One application with two independent centralized PostgreSQL workspaces. Read START_HERE.md for local setup and DIGITALOCEAN_DEPLOY.md for existing production configuration. Run from this complete application root.

- Sierra Healthcare: DATABASE_URL → defaultdb.
- Sierra Life: SIERRA_LIFE_DATABASE_URL → apex_sierra_life.
- Root WSGI entry point: run:app. Root Python entry point: launch_apex.py.
- Preserve existing credentials, database identities, independent migration profiles and signed intercompany configuration outside this package.

Excel dates use DD-MM-YYYY in downloadable templates and date-formatted reports. Uploads accept DD-MM-YYYY and DD-MM-YY; two-digit text years are 2000–2099 (30-11-26 means 30-11-2026). Native Excel dates retain their stored year, and existing ISO input remains compatible. Both workspaces share the same strict date parser. Invalid dates and month-first text are rejected with row-level validation. Optional blank dates, Sales PO No Change / [CLEAR], and existing MFG/EXP, payment and delivery business rules remain in force. Upload previews show four-digit day-first dates while database values and internal payloads retain their canonical representations.

Side cards use a compact single row: record reference, separated information fields and a right-aligned status badge. Rows stay 44 pixels high with 6-pixel gaps, in both Healthcare and Life. Long values retain their full hover text.

Card Customization expands above each supported left-list/right-preview workspace. Choose three information fields, set each field's preferred width in pixels (fields shrink to fit narrower queues) and optionally hide the record reference, then select Save My Cards. Settings persist independently per user, workspace and submodule. Card values come from authorized current records; compact queues retain their existing filters, selection, pagination and preview. The right ASN preview supports authorized status changes and batch allocation through the same transaction services as full details.

Each ASN contains one PO line and item, with multiple stock sources allowed. New ASN creation allows an optional date of today or later. Approved creation, approval and rescheduling require a strictly future Saudi delivery date. Existing Approved ASNs remain active throughout their scheduled day. When a New/Approved ASN becomes overdue it enters Review. The background worker immediately releases only its remaining physical reservations and PO commitments and removes it from active scheduling. Review ASN records the mandatory actual human reason before changing the status to Not Delivered; it does not repeat the release. Blank dates do not expire. Confirmed deliveries and returns retain their physical history.

Cancelled, Rejected and Not Delivered ASNs are read-only except for the authorized Re-Open ASN action at the bottom of full details. Reopening requires an explicit New or Approved status, a reason, a strictly future delivery date and sufficient canonical PO capacity. Approval permissions apply to the selected status. The same booking receives that exact status with its PO commitment restored. Old allocations remain released; fresh physical allocation is required. Returned ASNs remain permanently locked. Closure and reopening reasons remain in Status History.

ASN and requested delivery dates use Asia/Riyadh calendar dates and cannot be in the past. Friday/Saturday are muted, selectable delivery days. New manual MFG dates must be before today and EXP dates after today and MFG. Existing lot history and authorized expired-stock handling remain separate. Actual operational events default to today and reject future dates; planned dates and filters retain their own rules.

Manual Warehouse and Operations physical holdings remain indefinite. The separate Sales requester-response deadline remains three days from the Warehouse response, with owner-specific release on rejection or unanswered expiry.

The existing background worker starts through run:app without a user login. It uses independent workspace identity checks, transaction locks, bounded batches and per-ASN commits. It wakes at Saudi midnight, catches up on startup, retries deferred work and retains the existing three-day response maintenance. No additional scheduler service is required.

Healthcare migration head: 20261129_0240_asn_review (local and cloud histories remain separate). This additive migration permits the Review status without rewriting historical rows or reservations. The preceding quantity migration and its audit fields remain intact. Sierra Life head: life_0012_stock_lifecycle, unchanged. Applied migration scripts and source-integrity manifests remain protected.

The Sales PO template is generated and validated entirely in memory; downloading does not depend on an XLSX asset, working directory or filesystem write. The template and export contain 38 columns, with INVOICED QTY as the editable historical fulfilment target. For existing lines, PO Number and Line Number identify a partial update. Blank/omitted values remain unchanged; zero is explicit. Confirm the comparison with a correction reason. Actual invoices and warehouse movements retain their own history.

The Sales PO line popup supports authorized Ordered Qty and effective Invoiced Qty corrections together. Remaining Qty is Ordered minus effective Invoiced, active PO Booked, active On Hold and DOE, plus separately authorized adjustments. Physical Delivered Qty is absent from the popup and is not deducted again. A separate canonical fulfilment-capacity guard protects physically issued quantities awaiting invoicing from duplicate booking/delivery. Monetary totals recalculate with the same quantity basis. The compact DOE Details section preserves posted/reversed entries and existing financial permissions. Existing historical-opening corrections require Admin authorization.

Both workspaces use one calendar field for a single date or inclusive range on applicable filters. Select one day and Apply, or select a second boundary and Apply. Reverse selections normalize automatically; Clear removes the filter. Each business date remains a separate filter and historical dates remain available. Operational fields that require one actual date remain single-date inputs.
