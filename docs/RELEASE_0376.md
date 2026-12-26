# APEX GEN2 0376 · Sierra Healthcare

This release continues APEX_0375_DigitalOcean_CMDOR.zip. Its two changes concern invoice ASN details and Warehouse replies to PO Delivery requests. Sierra Life, attachment permissions, OneDrive settings and Stock Adjustment exports retain their 0375 implementations.

## Invoice Status Updates

APEX saves the ASN number and its scheduled delivery date when it saves a verified invoice connection. A confirmed Transfer Out can establish that connection. Warehouse staff retain their existing transfer permissions. Automatic reference updates grant no additional invoice editing rights.

- The source is the matching booked line and item on the invoice. The service checks permanent IDs on active invoice allocations, confirmed delivery coverage, reconciliation records and verified booking selections. A PO, item, typed number or matching quantity alone cannot link an invoice.
- A booking without a scheduled date supplies its number immediately. The delivery date remains empty until the booking is scheduled. Renaming or rescheduling a booking updates its linked invoices in the same transaction. The first-added timestamp survives automatic changes.
- Status Updates shows each distinct booking with its own date. For multiple bookings, the register retains a combined searchable reference. The existing single date field used by workflow rules holds the latest date only once every booking has a schedule. The displayed schedule and register export use the individual pairs.
- Manual conflicts appear under Review Required. Compare the saved values and the verified booking details before using the existing authorized correction controls. The automatic update leaves approvals, GR, POD, payment, delivery confirmation, prices and historical line workflows alone.

## Warehouse replies

In Warehouse → Delivery Requests, open a PO Delivery request and choose Prepare Stock Response. Direct remains selected initially. Choose ASN, select the lines and click Next. Choose a booking mode above ASN Number.

- **New Booking** retains the existing status, delivery date, quantity, proforma and optional allocation controls. A duplicate number prompts the operator to use Existing Booking.
- **Existing Booking** uses Enter or Lookup to retrieve an exact ASN for the authorized selected lines. Check the read-only details and choose Send ASN Response. This works even when the booking has used all bookable quantity. The reviewed selection is valid for 15 minutes. Look up the number again if the booking changes or the review expires.

Both request views show Existing ASN shared and the values at the time of the reply. The response history keeps the original identity and snapshot. Sharing leaves the original booking, request links, stock and invoice connections intact. It emits the ordinary response event once on commit. Email delivery continues to depend on the existing channel preferences and sender configuration.

## Deployment and rollback

Use the installed Stage 2 App Spec and the normal paired PRE_DEPLOY job. The package retains deploy/app.yaml. Preserve existing application bindings, secrets, capacity, domain and deployment triggers. No new credentials, scheduler, manual marker or YAML upload is needed for an already configured Stage 2 deployment.

Healthcare advances from 20261225_0374_warehouse to 20261226_0376_asn. Both Healthcare migration profiles contain the same additive revision. It adds optional JSONB fields for invoice details and reply snapshots, a BIGINT relationship between reply revisions and ASNs, and a recovery checkpoint. Sierra Life stays at life_0053_documents. Keep automatic migration limited to PRE_DEPLOY and web startup read-only.

The Healthcare recovery worker waits 245 seconds after startup to allow the previous release to drain. It then processes up to 100 invoices per committed batch, with bounded lock waits and a PostgreSQL advisory lock. Business changes and progress commit together. Other workers can resume from the checkpoint. The worker exits when finished. No screen, login or timer repeatedly refreshes the invoice list. A deployment restart can resume an interrupted pass. The local hc_asn_recovery row for verified-invoice-asn-0376 records through_id, upper_id and finished_at.

For code rollback, redeploy the previous compatible CMDOR release with the same configuration. Retain the additive schema, checkpoint, reply history and both Alembic histories. The older interface does not present the new reply choice or maintain new invoice projections. Do not downgrade or stamp either database.

## Verification

Local checks used two disposable PostgreSQL databases, the paired Flask application, authenticated test users and Chromium. No production records were modified.

- Created invoices directly against a booking and with separate booking selections on individual invoice lines. Reopened single and multiple ASN invoices in read-only Status Updates. Checked leading zeros, DD-MM-YYYY, register search, exported date pairs and next actions.
- Linked an unscheduled booking, scheduled it later, renamed and rescheduled one ASN across two invoices, and verified that the other date and the first-added timestamps stayed intact. A wrong line with the same item and a view-only manual update were rejected.
- Confirmed Transfer Out with an existing invoice and with a previously linked invoice as a Warehouse user with Invoice View. Checked a failed stock validation, a full rollback after staging, and a replay of successful confirmation. The stock movement and transfer occurred once. The scheduled and transfer dates were different.
- Exercised correction records at the database and service layer. Removing the final connection cleared automatic values. A confirmed delivery kept its independently verified reference. A replacement allocation followed the new booking. Tested manual conflict preservation and resolution, historical line identity, unrelated invoices, nested rollback, interrupted recovery, resume and a completed rerun. The worker test shortened only its initial wait.
- Tested the two Warehouse choices, switching modes, Enter and Lookup, duplicate rejection, stale lookup, mismatched lines, permission revocation and both saved views. Repeated a zero-balance share with five units already allocated. The original active allocation, position quantities and activity rows stayed unchanged. Concurrent submissions produced one response and one PostgreSQL requester signal. Celiac and Private responses excluded ASN options and rejected direct ASN submissions.
- Ran the Healthcare migration and read-only startup checks on the local pair. The original 0375 application accepted the verified newer schema. Checked both health paths and the packaged deployment configuration.

Live DigitalOcean cutover, production data volumes, production email delivery and production permissions were outside this local verification. No live deployment was performed.
