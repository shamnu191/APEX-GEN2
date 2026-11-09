# Simple PO amendments and optional email — build 0120

> **Historical0120 guide.** Follow [the current0121 guide](../00_READ_FIRST_0121_INTERNAL_FACTORY.md) for internal Sierra PDF/review, Confirmed Orders, local Dispatch and receiving authority. Its current instructions supersede the0120 Sierra email and new-order direct-receiving flow below.

## Add items to an existing Purchase Order

Open the Purchase Order and select **Amend PO**. Search the existing supplier's Item Master, select **Add Item**, enter a positive whole-number **Ordered Qty**, and select **Save Amendment**. Add more items before saving if needed. Use **Delete** to remove an unsaved addition, or **Cancel** to leave without adding lines.

There is no separate Review or Confirm screen. A reason, email, special PDF, or additional sending step is not required.

The same PO number and canonical PO identity remain in use. The new lines receive unique PO Line Numbers. The existing line quantities, Factory/Supplier responses, ETAs, receipts and other history remain attached to their original lines. Existing PO items can be inspected using the disclosure above the item picker; they do not need to be entered again.

### Already placed POs

Saving adds the new items to the current placed PO immediately. For a Sierra supplier, the added items become available in the **same Factory → Order Request**, awaiting Factory response. The relevant Factory users are notified. Earlier confirmations and ETAs remain intact; the overall PO may show Partially Confirmed while the new lines await a response.

No amendment email is sent automatically, and saving does not record an email as sent. Saving an amendment does not create physical stock or receive goods.

### Draft POs

Saving additional items to an unplaced draft leaves it unplaced. Complete the normal authorized **Place Order** action when ready; the current PO lines then become available to Factory where applicable. Placement does not require ERP SMTP.

### Concurrent changes and retries

If another user changes the PO while the form is open, the application asks you to reload before saving. Repeated submission of the same save does not add another copy of the new lines. Only authorized Procurement users can amend a PO; Factory confirmation permission does not grant amendment access.

## Optional email remains available

Use **Send Email** from the PO's normal view whenever you need to prepare its current message and PDF. Saving an amendment does not require using this function.

- **Email Created** prepares an external draft. It does not send the email or change PO quantities.
- **Send via ERP** submits the reviewed email through the existing central sender when configured. A version already placed through Place Order or Save Amendment can still receive its first optional email.
- **Download PDF** provides the normal current PO document. No special amendment document is required to save additional items.

Current PDFs and email subjects retain the original PO reference and identify the current document version when appropriate. Previously prepared email/PDF snapshots remain associated with their own versions.

## Sending externally

After **Email Created**, use **Copy Email**, **Open Email Client**, or **Download Email (.eml)**. The `.eml` contains the prepared recipients, message and PO PDF and is marked as an unsent draft. Client support varies; download and attach the PDF manually if your email client does not preserve the attachment. Attach any additional supporting documents in your external client.

You must actually send the message through Outlook or your chosen email system. Only afterward select the explicit confirmation and **Mark Sent Externally**. This records your confirmation of sending; the ERP does not independently verify recipient delivery.

Email sending after an already placed PO or saved amendment does not place it again or duplicate its Factory notification. The system prevents repeated successful email submissions for the same document version. An older prepared draft cannot be used to send or confirm a later amended version; reopen the current PO email instead.

A provider acceptance is recorded distinctly from verified recipient delivery. An uncertain ERP transport outcome remains blocked from automatic duplicate sending until it is reviewed through the existing email workflow.
