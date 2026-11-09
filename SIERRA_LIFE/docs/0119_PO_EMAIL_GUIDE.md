# Purchase Order email guide — build 0119

> Build 0120 update: PO placement no longer requires email, and Save Amendment applies additions to an already placed PO immediately. The amendment-issue instructions below describe build 0119. Use `0120_PO_AMENDMENT_EMAIL_GUIDE.md` for the current workflow.

An authorized Procurement user can save a Purchase Order and prepare its email later. A configured central ERP sender is optional. The existing PO reference, items, quantities and approval rules remain in effect.

## Open a saved Purchase Order later

1. Open **Procurement → Pending Orders** and find the saved PO.
2. Open its details and select **Send Email**.
3. Review the supplier recipient, optional CC recipients, subject, message and Purchase Order PDF.
4. Choose **Email Created** for an external email system, or **Send via ERP** when the central sender is available.

Opening the composer, downloading a PDF or closing the composer does not send or place the PO. Saved POs retain the same PO number and line identities. Authorized users can reopen the composer and recent email history from the PO after preparation or sending.

The **To** address comes from the current Supplier Master. Correct an incorrect supplier address through the authorized master-data workflow, then reopen the composer. Add CC addresses using the existing recipient field. Subject and message text can be reviewed and edited before preparing or sending.

## Email Created — send through Outlook or another client

Select **Email Created** to save a prepared email and its exact PO PDF. The resulting panel shows **Prepared · Not sent** and provides:

- **Download PDF**: the PDF saved with that prepared email.
- **Download Email (.eml)**: an unsent message containing To, CC, subject, body and the PO PDF attachment.
- **Open Email Client**: a `mailto:` handoff containing the prepared recipients, subject and message.
- **Copy Email**: the prepared recipient details, subject and message for pasting into an external client.

Email-client support varies. The `.eml` file is marked as unsent; a client may require opening, importing or copying it into a new draft. A `mailto:` link cannot attach the PDF automatically. If your client does not preserve the attachment, download the PDF and attach it manually. Supporting documents selected in the ERP composer are for **Send via ERP**; attach those separately in the external client.

**You must actually send the email through your external system.** Creating, copying, downloading or opening the draft does not send it and does not place the order.

After sending the reviewed message and PO PDF externally, return to the prepared email, select **I have actually sent this email and its PO PDF using my external email system**, and select **Mark Sent Externally**. This records your confirmation and completes the authorized placement transition for that version. It does not claim independent verification of recipient delivery.

Do not confirm an old draft after the PO or supplier recipient has changed. Reopen the current PO, review it and prepare a fresh email. The system rejects stale confirmation and prevents repeated clicks from placing the same version twice.

## Send via ERP — optional central sender

When the existing central ERP sender is configured and enabled, **Send via ERP** uses that service with the reviewed To, CC, subject, message and selected attachments. The current official PO PDF is included by default.

If the sender is unavailable, **Email Created**, PO preparation and PDF download remain available. The ERP does not automatically substitute a personal mailbox.

A successful ERP submission means the provider accepted the message; it does not prove delivery to the recipient. A failed send is recorded and does not place the order. If a submission has an uncertain result, the application blocks another placement/send while it requires review, so a potentially accepted message is not automatically resent.

## Amended Purchase Orders

Use **Amend PO** to add authorized items to the same PO. After confirmation, reopen **Send Email** to review the current amended document. The subject and PDF identify the amendment/version, while retaining the original PO reference and all current lines.

Issue the current amendment using either **Send via ERP** or the externally sent confirmation above. Preparing the amendment email alone does not issue it. Earlier prepared email/PDF snapshots remain associated with their own versions and cannot be used to issue a newer version.

For eligible Sierra POs, formal placement or amendment issue exposes the appropriate lines in the same Factory Order Request. Email preparation alone does not notify Factory as a placed order.

## Recorded history and quantities

Email history distinguishes prepared drafts, external handoffs, user-confirmed external sends, ERP submissions and failures. Related audit entries retain the actor, PO, document version and action; external confirmation retains who confirmed it and when.

Email preparation, sending and placement do not create supplier confirmations or physical stock. Ordered quantities, existing confirmations, receipts and inventory are maintained by their respective authorized workflows.
