# APEX GEN2 0385 · Mobile invoice and navigation update

## Deployment

Use the existing DigitalOcean deployment, paired databases, private settings and PRE_DEPLOY job. The App Spec in `deploy/app.yaml` is unchanged. Keep the same signing keys and session settings. No new schema revision, data repair, manual database command or new background task is needed. As in 0384, allow PRE_DEPLOY to synchronize the document registry before web traffic switches to the release.

Healthcare reuses its invoice slots and receipt rules. Life invoices now use the Life document registry for Invoice, GR and any configured additional attachments. A Life administrator can assign destinations and access through **Document Storage Settings**. Existing destinations are retained. An unconfigured destination cannot accept an upload. Life uses its saved receipt flag for GR and has no separate POD stage. Required files are governed by the existing Confirm documents action. The deployment does not transfer files, rewrite invoices or post stock.

## What changed

- Invoice Details is the default on phones and tablets. The second tab is GR & Payment Summary, or POD & Payment Summary for a direct customer. The header stays in view. A saved summary link opens that tab. List cards, individual items and linked invoices use the same compact view.
- Attachments and Status Update follow the summary and activity. The Healthcare form reuses its status, correction, remark and document handlers. The Life form uses its authorized header action, reason and current version. Life activity shows only the selected invoice's creation, edit and cancellation milestones on demand. The internal audit payload stays private.
- Back to List is available in the Stock Adjustment creation steps, individual review and pending approvals dialog. List navigation remembers the current filters, page and scroll position for the visit. The existing unsaved-work guard remains active.
- Authorized Aurora submodule cards use two equal columns. Existing links, ordering, shortcuts and single-option routing remain in place. The desktop layout, top bar and workspace navigation remain unchanged.

## Verification on disposable data

The source was the complete 0384 CMDOR archive. All 3,681 baseline files matched the supplied 0384 ZIP byte for byte before edits. Tests ran locally with two separate PostgreSQL databases, authenticated workspace sessions and different local user IDs. No production data or credentials are included.

| Area | Observed result |
| --- | --- |
| Mobile layouts | WebKit phone and tablet, including an iPhone-sized standalone-mode simulation, and touch Chromium phone and tablet layouts exercised both themes. The invoice tabs measured equal widths. Repeated tab switches on loaded summaries produced no further invoice or document reads in the measured cases. |
| Invoicing | Card selection, item view, direct summary links, a linked Sales PO invoice, the Life detail URL and Back were checked. Switching tabs on a 12-line invoice retained the search, page 2, separate scroll offsets and a draft reference. A rejected reference retained the input and displayed an adjacent error. |
| Writes and access | Healthcare receipt and payment updates, a remark with history, and Life header edits were committed locally. Updated badges and references appeared in place. Direct customer showed POD only. Reader controls were restricted. The Life edit endpoint denied a view-only POST and rejected a stale editor version. |
| Documents | Local metadata and unconfigured destinations were exercised. Simulated attachment responses covered failed upload, retry, preview, download, removal, required replacement and reattachment for Healthcare POD and GR and Life GR. No file content was fetched before the user requested it. |
| Stock Adjustment | The page 2 pending register with search and scroll was restored in both workspaces. Creation, review, and bulk navigation were exercised. Changing a location review remark triggered Stay or Discard. Reverting it returned without a warning. No approval or stock movement was submitted. |
| Submodules and regressions | Tested both workspace hubs. The 11 Healthcare Operations links occupied two equal columns at 320, 390 and 820 CSS pixels with no clipped labels. A 35-line Healthcare PO scrolled and Request for Delivery retained the selected PO and line identity. Desktop Chromium kept the original invoice pane and All requests control. |
| Release | Both migration histories and workspace pairing passed the local deploy gate. The application returned HTTP 200 from readiness. The packaging gate checks source integrity for local and cloud profiles and validates the DigitalOcean App Spec schema with doctl. |

## Verification limits

The browser runs used emulation. Physical iPhone Safari, an actual Home Screen installation, Android hardware, production accounts, a live OneDrive tenant and a DigitalOcean traffic cutover were not tested. During unrelated concurrent test-session reconnects, a notification-count request briefly returned 503 and recovered. The notification service is unchanged. Live device, tenant and deployment behavior require verification in their respective environments.

