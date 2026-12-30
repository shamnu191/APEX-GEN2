# APEX GEN2 0392 · Sierra Healthcare Request for Delivery

This release continues APEX_0391_DigitalOcean_CMDOR.zip. The routing instructions below supersede the first step of the 0391 ASN intake instructions.

## Requester and coordinator workflow

- For PO Delivery, select the PO by radio or row, choose the lines, enter the request details and select **Submit for Approval**. The Sales PO shortcut retains its review and confirmation. The saved DRQ reference appears on return.
- For ASN Request, choose one or more POs and lines. Select a single day or the start and end of an inclusive window in **Requested Delivery Date**. The earliest allowed date is tomorrow in Saudi Arabia. Review the request, then select **Submit to ASN Booking Request**. My Delivery Requests shows **Pending ASN Booking**.
- An original ASN request goes directly to its coordinator. Its first handoff creates no approval entry, Warehouse review, booking, reservation or issue. The requester can see the selected lines. A coordinator needs the existing Operations → ASN Booking Request View and Edit access to respond. Booking, allocation, GL and record permissions still apply.
- Coordinator choices are staged until **Submit Response** is confirmed. Direct Delivery still requires a replacement decision and normal approval on the linked PO request. Warehouse can still forward an approved normal PO. Coordinator booking dates remain separate.
- Existing requests stay in their current state. An authorized correction to a returned original ASN request resubmits it directly on the existing task. Reopening a rejected original ASN request retains its old decision and records a new cycle under the same DRQ.

## Submission recovery

On 0391, a radio outside the submitted PO form was recorded as an unrelated draft. The workspace guard cancelled the write after the form had disabled the button, leaving no usable submission to resume. Only the temporary PO picker is now excluded. The form checks other drafts before locking and acknowledges only the submitted values after commit.

New forms use an actor-specific submission key in the existing Healthcare workflow ledger. The key, payload digest and request link commit in the same transaction. If the browser loses the PO reply it reads the saved outcome once and checks again on explicit retry. A pending outcome cannot trigger a second write. A changed payload cannot reuse a committed key. No polling or local storage of business data was added.

## Deployment and rollback

Continue with the existing Stage 2 DigitalOcean service and PRE_DEPLOY job. Preserve the live App Spec, environment and secret bindings, database identities, URLs, session keys and workspace pairing. Do not set automatic migration on web workers.

1. Deploy the complete release through the existing GitHub deployment. PRE_DEPLOY verifies the pair and applies Healthcare revision `20261230_0392_reopen` after `20261230_0391_asn`. Both Healthcare profiles carry the identical file. The revision expands the reopening history check to permit Pending ASN Booking alongside Pending Delivery Approval. It changes no historical rows. The reviewed source fingerprint and the validated database constraint are checked. The migration takes a no-wait lock. On sustained contention let the job stop and retry once the lock is free.
2. Let readiness and routing drain complete. A form already open on the previous release may still show its old wording. Use newly opened forms for the updated workflow after cutover. Leave unfinished drafts intact.
3. For code rollback, pause new ASN handoffs and coordinator actions, retain the expanded schema and all history and redeploy the compatible prior application with the same bindings. Resume the updated routing on 0392 or a compatible successor. Never stamp or reverse the migration. Sierra Life remains at `life_0055_adjust_zero`.

## Local verification

Checks used synthetic records, separate requester, approver, Warehouse, coordinator, view-only and administrator accounts, and an isolated PostgreSQL database pair. No production records were used.

- Reproduced the 0391 dialog, disabled button and zero POSTs in Chromium. In the repaired desktop radio and mobile row flows, each action produced one POST, one DRQ and one first approval. Sales PO review created nothing until confirmation and returned to the selected PO with the reference.
- Exercised invalid quantities, server rejection, corrected entry, double activation, keyboard submission, another dirty editor, leaving a draft and choosing Stay. Simulated HTTP 500, timeout, interrupted submission and persisted page restoration. Inputs and action labels survived and the loading overlay cleared. Dropping the reply after commit caused one read and no second POST.
- Concurrent submissions from two sessions with the same key returned the same reference for both PO and ASN tests. Each produced one request. Changed payloads were rejected. Another account could not obtain the saved outcome. A forced failure at the routing audit rolled back the request, lines, task, notification and submission key. The same key then succeeded on retry.
- Multi-PO intake immediately reached the authorized coordinator with exact quantities and dates, one current task and no approval or Warehouse entry. Only authorized responders had pending actions. A view-only response was denied. Stock and booking counts were unchanged. Tested Direct Delivery, rejection, normal Warehouse forwarding and the requester’s resulting view. Retrying the Direct Delivery conversion created no duplicate.
- For a New ASN plus an existing ASN, generating the draft GL and attempting an incomplete response changed no bookings or allocations. Final response created one booking and one allocation, linked both outcomes, left physical stock unchanged and reduced the coordinator queue and badge from six to five. Replay was rejected.
- Tested 0391 returned and rejected requests, corrected and resubmitted dates, history, stale actions, authorized tracking previews and original task reuse. Both the atomic correction and the older two-step form worked.
- Chromium at desktop and phone widths exercised new and edited requests, cross-year selection, single dates, clearing, review, going back and switching from a range to a single day. A shared calendar harness also checked Saudi midnight rollover and ordinary PO selection of today. The server rejected today and invalid ranges for ASN. Standalone mobile mode was simulated in Chromium.
- The paired migration job passed. Both running 0391 and 0392 returned HTTP 200 for liveness, readiness and authenticated request pages against the upgraded pair. Actual DigitalOcean cutover, production load, physical installed devices, native browser history eviction and every unrelated module were outside this local verification.

