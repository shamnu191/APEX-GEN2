# APEX GEN2 0372 · Sierra Healthcare invoicing

Based on the complete 0371 DigitalOcean distribution. These instructions supersede the 0371 pane instructions. The existing invoice document types, permissions, filenames, storage destinations and permanent file identities continue to apply.

## Saving status and attaching a document

Choose No, POD or GR on the selected invoice. A correction to an earlier status still requires permission, a reason and a current invoice version. Existing downstream restrictions apply. Direct Customers have No and POD. Enter an early RGR proforma in Status Update. There is one editable proforma field.

| Confirmed status | Add Attachment |
| --- | --- |
| No or under review | Hidden |
| POD | POD only, if the authorized slot is free |
| GR on an eligible invoice | GR only, if the authorized slot is free |
| Fully cancelled | Hidden |

The application checks the saved invoice and resolved category again when reserving the upload. Receipt files are optional. A status change never removes either file. Upload and removal never change the receipt status. Use Other attachments with the invoice actions for the remaining types.

Expand Physical Delivery Details for delivery coverage and stock history. The reference row stays below the status bar in either position. Show Transfer Out opens the authorized transfer or its source-filtered list. Saved POD and GR appear in that order when visible. Select a filename or use Preview and Download according to the file permissions. Existing stored filenames remain unchanged.

## Administrator removal and recovery

1. Select the red trash icon beside Download under the specific file. Check the invoice number, document type and exact filename before confirming. Cancelling the dialog makes no storage change.
2. APEX checks the signed confirmation, workspace, owner, original drive and folder ancestry, item ID, size, name, file digest and version. It records the verified target, sends a conditional DELETE by item ID and checks the result in the original folder. The application does not issue a permanent purge or follow the current upload mapping to another folder.
3. The slot remains occupied until verification succeeds. APEX checks the original ID and exact name, revalidates the original folder and examines its complete listing, including continuation pages and the child count when supplied. A single missing-item response cannot release the slot. A conflicting file, incomplete listing, changed version, timeout or lost access requires review.
4. For an unconfirmed operation use Refresh documents, then Review POD or Review GR. Retry removal checks the stored target first. If a prior attempt verified that target and it is already absent, APEX reconciles the original operation without deleting again. For a pending upload use Recover upload. A transfer in progress retains its slot until it finishes or its existing lease expires.
5. Use Exception recovery → Verify missing only after an administrator independently investigates the original location. This action checks absence without sending a DELETE. Restore access and investigate conflicts before retrying. APEX does not automatically remove unmatched files left by earlier builds. Do not rename or overwrite a different file to clear an error.

## Findings and local verification

The original browser failure was reproduced against a disposable invoice. The 0371 status POST returned 200 and PostgreSQL recorded POD, then the browser showed “invalidateFilterOptions is not defined”. The register now closes obsolete menus through the existing filter component. Counts and open summaries refresh after commit. If rendering fails after a confirmed save, the client reads the invoice and register again without repeating the mutation.

The original attachment popup sent a signed removal request. The 0371 service verified the target and called the Microsoft adapter. An HTTP 204 response led straight to the local removed state. With a simulated 204 that left the file in its folder, the original service cleared the live slot even though the remote test object remained. This reproduces a specific failure in the confirmation logic. The cause of any particular production event has not been established.

The following checks used the local application, a disposable PostgreSQL database pair, synthetic accounts and invoices, Chromium and a simulated Microsoft Graph transport. No customer files or live Microsoft storage were used.

| Check | Observed result |
| --- | --- |
| No, POD and GR | All six transitions passed. Corrections retained their reasons. Empty reasons and stale versions were rejected. The page showed the server message and retained the last confirmed status on rejection. |
| Register and Full View | Inline changes, full detail and return, leaving and re-entering filtered results, counts, facility options and open summary refresh passed. A simulated post-save render error and double click produced one status POST followed by a read. The draft proforma survived. |
| RGR and Direct Customers | The early proforma survived reopening and advanced to the RGR step after GR. Direct Customers in All Invoices, their own list and a full link displayed POD only. A GR upload request was rejected before the simulated provider. |
| Links and layout | Zero, one and two linked transfers, single-record links and source-filtered list links checked. Both linked destinations returned 200. The row stayed accessible with physical details closed and open. Dark and light layouts and a 390-pixel viewport with a long filename were inspected. Delayed metadata did not appear on another invoice. |
| Attachments | Neither file, POD only, GR only, both orders of upload, retained files on No, preview, download, cancellation of removal, exact confirmation, icon order and re-upload passed. The status popup had no type selector. Other attachments remained available separately. Disabled uploads during a pending status response re-enabled after confirmation. |
| Access and concurrency | Read-only and non-admin accounts had no Delete icon. Both received 403 for direct removal. Cancelled records were read-only. Concurrent uploads and repeated request IDs produced one file. A receipt correction during validation blocked reservation. A concurrent removal produced only one DELETE. |
| Uncertain remote results | A retained item after 204, a changed tag or content, a moved item, missing access, ambiguous 404, 503, partial listing and same-name replacement all kept the slot occupied. A conflict on the second folder page blocked release. A lost upload response was recovered. Lost delete responses and a forced local database failure after remote success were reconciled without another DELETE. |
| Deployment | Local paired PRE_DEPLOY and read-only database checks passed. The two local health endpoints returned 200. No schema or App Spec changes are required. |

## Deployment and live verification boundary

Use the existing Stage 2 App Spec, PRE_DEPLOY job, environment bindings, document approvals and signing keys. No data cleanup, additional polling, database migration or new environment variable is needed. Reopen Invoicing to load the versioned controls. Application rollback uses the previous compatible build and the unchanged databases. Rolling back code cannot restore a removed document.

Live OneDrive behavior and a DigitalOcean cutover were not tested. No authorized disposable Microsoft test folder was available in this environment. To verify a deployment, use an approved test setup and disposable invoices and files. Confirm the exact original item disappears from the active folder, the other document and status remain unchanged, and re-upload is offered only for a free slot matching the saved status. Retain the audit references. Never use customer documents for this test.
