# APEX GEN2 0371 · POD and GR in Sierra Healthcare Invoicing

## Using the pane

Open Operations → Invoicing and select an invoice. Documents appears above the status updates. Select a type when both are available, then choose a file. With a single remaining type, use Upload POD or Upload GR. The upload starts when a file is chosen. Select the saved filename to preview or download it with the existing document permissions.

Direct Customers use POD only. The resolved invoice classification applies in every sublist and on direct links. The original Attachments dialog retains other document types and existing administrative recovery controls. No administrative removal or replacement control was added to the pane. An uncertain upload occupies its slot until resolved. Refresh reads local metadata. Check the result in Attachments before retrying an uncertain transfer.

Uploads do not update receipt status, workflow references, dates, payments or invoice data. No new document requirement was added. File transfers still require the existing OneDrive approval, runtime switch, field destination and document permissions.

## Naming and identity

Both entry points use the original document types and the same live file constraint per invoice and type. Names are generated only on new POD and GR reservations. The original upload name remains in the file and audit metadata. The pane and download use the actual stored filename. Existing files are never renamed by this release.

The external reference and hospital internal PO come from the linked Sales PO header and line, matched on both permanent IDs. The naming query follows the register's current effective lines for active invoices and the recorded lines for cancelled invoices. It keeps distinct reference pairs in invoice-line ID order, skipping blank optional components. It preserves the validated extension, leading zeros and internal hyphens. Incomplete or unsafe references, excessive name length and name collisions stop the upload. The server does not truncate references or add a suffix to force a match.

## Verification

Local testing used two independent disposable PostgreSQL databases, Chromium, simulated Microsoft authentication and an in-memory OneDrive provider. The tests exercised the application’s actual HTTP endpoints, document policies, reservation transactions, file transfer adapter and audit records.

- Direct Customers, All Invoices, linked and unlinked Direct Customer records, direct links, Full View and Quick View were checked. GR uploads returned HTTP 403 before any remote request. A historical GR stayed stored and hidden after a test classification change.
- Both upload orders, all four document states, existing Attachments uploads, reopening and light and dark styling were checked. A proforma draft survived uploads. Changing invoices while a transfer was delayed kept the result on its original invoice. Selecting invoices made zero Microsoft requests.
- The saved and downloaded files matched the upload bytes. Checked names included INV-2026-04213-4600206263-005555-POD.pdf and the corresponding GR, a blank internal PO, leading zeros, repeated and distinct PO pairs, embedded hyphens and an uppercase extension.
- An invalid PDF and a simulated outage allowed safe retry. A lost transfer response stayed pending and unavailable. Concurrent attempts and a retry of a completed request produced a single live file. An occupied remote filename was preserved.
- A view-only user could read allowed documents and could not upload. Additional invoice attachments and a Sales PO approval retained their earlier naming rules. The paired PRE_DEPLOY and read-only checks passed with no schema changes.

## Deployment

Use the existing Stage 2 App Spec, normal GitHub deployment and paired PRE_DEPLOY gate. No database migration, permission change, approval reset or file backfill is needed. Existing open Invoicing pages can be reopened after deployment to load the new controls. Reverting the application to 0370 keeps the same document storage and schemas.

Live Microsoft tenant access, production records and DigitalOcean cutover were not tested.
