# APEX GEN2 0393 · Administrator access to Clear Allocation

This release continues APEX_0392_DigitalOcean_CMDOR.zip. The only business change is in Sierra Healthcare → Operations → ASN Booking → Page Info.

## Who can clear an ASN

**Clear Allocation** releases all eligible active allocations of the selected ASNs. It requires an active Healthcare Administrator profile and the existing ASN Booking and allocation permissions. ASN Edit, Allocate and coordinator access by themselves do not grant this action. The current record scope still applies. Administrators find the button beside **+ Add ASN Booking**.

In 0392 the bulk controls and service used the ordinary Allocate permission. In 0393 the server applies a separate permission to the button, dialogs, script, list, full selection, review, confirmation and card refresh. It checks the current administrator role and grants again under lock, including on a retry. Previously opened dialogs cannot authorize a release after revocation.

The regular line controls for Allocate, Remove Allocation and Edit Batches keep their existing permissions. The change leaves entry, automatic release, eligibility, posting and audit logic in place.

## Deployment

Use the existing DigitalOcean App Spec and paired PRE_DEPLOY job. Neither database needs a migration or backfill from 0392. No new settings or grants are required. Once the previous containers have drained, reopen the ASN Booking page in older tabs to refresh visible actions. A rollback to 0392 restores its broader bulk permission.

## Local verification

- Reproduced 0392 access with two non-administrators on disposable PostgreSQL records, including one account with Allocate and no entry permission.
- Checked four profiles in Chromium at desktop and mobile sizes and in simulated standalone mode. Only the administrator received the bulk controls and script. Opening the page made no bulk request. The administrator could open the list, review a selection and cancel. Add ASN Booking remained visible for accounts with entry access. No empty group appeared for the other profiles.
- All five endpoints returned HTTP 403 for a non-admin editor with coordinator and allocation access, a user with allocation access alone and a viewer. Revoking the administrator role after review, while confirmation waited for locks and during a retry also denied access. Denials left the tested reservations, stock, bookings and bulk action and audit records unchanged.
- An administrator released 80 PCS from two batches. This created one audit entry and one action receipt. Replaying the same confirmation caused no additional release. Other reservations, physical quantities and bookings remained unchanged.
- Non-admin allocators removed the individual allocation, allocated 50 PCS and edited the batch selection to 80 PCS. The approved ASN retained its booked quantity of 80 PCS. A viewer could neither see the line controls nor submit a removal.
- Local liveness and readiness returned HTTP 200. The checks used synthetic accounts and a disposable database pair. Live DigitalOcean cutover, physical PWA installation and outbound email delivery were outside these checks.
