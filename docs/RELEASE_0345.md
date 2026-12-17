# APEX GEN2 0345 · 17 December 2026

Built from APEX_0344_Inventory_Celiac_ASN_Workflows_MDOR_Complete.zip. Healthcare uses **actual invoiced item quantities** for Celiac Delivery Notes. The confirmed scope excludes meal pricing, VAT division and manual meal totals. Existing bread and meal calculations remain available under PO Delivery.

## Deployment and access

The [current automatic deployment instructions](../DIGITALOCEAN_DEPLOY.md) supersede the original rollout procedure. These historical notes describe the functionality and checks of 0345.

Healthcare advances from 20261217_0344_inventory to 20261217_0345_notes. Life remains at life_0050_remarks. The revision creates permanent BIGINT note, attachment, line, event and quantity identities, a nullable request link, access registration and a transfer coverage trigger. Invoice-backed requests use explicit quantities. The existing Celiac field check and box-size trigger retain the PO requirements while allowing these requests without a denominator or box size. The migration validates the revised check. Rehearse its lock duration on a representative database before deployment. No stock or financial backfill is required.

Assign Healthcare **Operations → Celiac Delivery Notes** View or Edit through the submodule access matrix. Note-based requests use the existing Sales Orders and Delivery Request grants and authorized record scope. Continue to use Celiac Hospital to maintain hospital-to-area mappings. Invoice selection follows the hospital's sales area and requires complete authorized invoice visibility. Operators select the hospital explicitly. Text similarities between invoice customer names and hospital names do not establish an identity.

## How to use the release

1. Under Celiac Delivery Notes, choose Create New Record, search for a hospital and select matching invoices. The first invoice fixes the Sales PO and internal reference. Review the combined item quantities before saving. Invoice details remain accessible in the saved record.
2. Use Add Delivery only for past deliveries outside APEX. Use the original reference when available. Each submission has its own retry identity. The server rejects a repeated reference and a matching confirmed transfer on the same date with the same quantities unless a distinct reference identifies another delivery. Separate deliveries on one date are allowed. Without a shared reference, two deliberately submitted manual entries cannot be distinguished from two different real deliveries. Check the history before entering them. Reverse an incorrect manual entry with a reason, then add the corrected delivery. Confirmed transfers are corrected through their originating workflow.
3. In a new Celiac Delivery Request choose **PO Delivery** for the usual calculations, or **Delivery Note Delivery** to search by hospital, area, invoice, PO or note number. The selected note supplies the original PO and items. Only the selected items with free quantities are offered. Warehouse uses Celiac Holding. The original requester still decides on exact and replacement responses.
4. Booked quantity tracks undelivered bookings. Remaining quantity subtracts net deliveries from invoiced units. Available quantity also subtracts booked and outstanding, unconverted commitments. Physical replacement quantities and original item coverage remain distinct. Prior confirmed transfers with unambiguous invoice-line links contribute automatically. Ambiguous historical links or pooled reconciliations across multiple transfers need source review.
5. Invoice membership can be changed before requests, bookings or deliveries exist. Existing requests and deliveries fix their source identities. Conflicting financial amendments and independent attempts to issue the same attached quantity are blocked. Cancelling an unused note releases its invoices and preserves its number. Numbering uses the complete internal PO and a locked sequence. A cancelled number is never reused.
6. Under Healthcare Inventory → Damage and Samples choose the type from the dropdown, one batch receipt and one or more positions. The selected positions stay fixed through review. Damage requires the destruction serial and posts on confirmation. Samples require remarks and another authorized approver. Older pending splits remain reviewable.

## Local verification

Tests used synthetic PostgreSQL pairs, authenticated Flask requests and Chromium with Gunicorn. Some isolated theme, dialog and inventory checks used a copy of 0344 with the modified components overlaid. No production data or physical stock was used.

- **Concurrent PO demand.** With 176 free, two concurrent requests for 100 produced one successful submission and one rejection showing 76 left. Rejecting the winner released its quantity. Two distinct bookings of 10 and 20 were accepted. A further 147 against 146 was refused. An exact response waited for requester approval. A replacement and an independent cancellation preserved the other commitments. Reopening above capacity was refused and later succeeded after release. An all-unable response released its own quantities. Tested single and bulk booking retries. Updated forms supply a request key. Older API clients omitting the key retain legacy behavior and should be updated before retrying a submission.
- **Invoice grouping.** Two invoices for 100 and 50 produced a single 150-unit item row on 5555-1. Concurrent additional saves generated distinct 5555-2 and 5555-3. Separate groups produced 8888-1 and 007-1. Tested a mixed internal reference inside one invoice, mismatched selection and amendment, duplicate invoice IDs, existing attachments, cancellation without number reuse, same-day manual deliveries, reversal and retry. A view-only account opened the register and received HTTP 403 on invoice selection and save. A submitted request was edited from 10 to 8 with approval versioning.
- **End-to-end note.** On a fully invoiced PO, manual deliveries of 40 and 20 left 90. Two requests went through approval, Warehouse Holding, response and requester acceptance. The table below shows the resulting balances. Repeated confirmation created one physical transfer line. The Sales PO remaining quantity stayed zero. Tests also covered a partial 5 then 15, physical replacement of 5 for 10 original units, split stock positions, a returned unit, a multi-owner confirmation with a shared event group and an independent invoice on the same PO line. Pending Celiac Excel kept the eight columns and separate reference comments.
- **Inventory.** At three positions 100, 50 and 30, damage with serial 00057 left 90, 45 and 27. Sample submission and rejection preserved those balances. A separately approved split left 86, 39 and 19. Tested wrong reviewer, wrong batch, duplicate position, zero, negative, changed and insufficient available quantities. A failed location prevented partial posting.
- **Browser.** Created a note from two invoices, recorded a past delivery and submitted a request through the rendered screens. Tested APEX light and dark with both emulated OS schemes in both workspaces, delayed host script, login, module changes, first tab, Alt + Q, reload and workspace changes. Checked a real Healthcare Sales Order quantity save, missing reason, modal and multi-step saves, delayed responses, a second edit, an unrelated draft, HTTP rejection, aborted save, Stay, Escape, Discard and genuine native browser exit protection. Administrator and ordinary-user paths were exercised.

| Event | Booked | Remaining | Available |
| --- | ---: | ---: | ---: |
| Both bookings accepted | 30 | 90 | 60 |
| First booking delivered | 20 | 80 | 60 |
| Second booking cancelled | 0 | 80 | 80 |

## Verification limits

Both migration source profiles are packaged. The cloud history ran on local PostgreSQL. The local history was checked at source level. See [0346 verification](RELEASE_0346.md) for the current deployment checks and limitations.
