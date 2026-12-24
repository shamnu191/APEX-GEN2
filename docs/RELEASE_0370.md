# APEX GEN2 0370 · OneDrive production verification

Based on the corrected 0369 DigitalOcean package. This update supersedes the direct 403-only requirement in the 0369 notes. It applies to Document Storage Settings in Sierra Healthcare and Sierra Life.

## Administrator procedure

1. With your own authorized Microsoft account, open an existing folder outside the entire Apex tree. Verify its exact item ID, its current path and that its drive ID matches the configured OneDrive drive. Check the full drive ID independently. The ending shown in APEX is a visual aid. A folder name, link, guessed ID or a failed request cannot establish existence. Do not grant the APEX application access to this folder.
2. In the intended workspace, reopen Administration → Document Storage Settings. Approve the production certificate, enter the outside folder's item ID, and check the separate confirmation only after completing the independent check. Click Test Connection. Changing the item ID or the approval choice clears the folder confirmation. Each submission requires a fresh confirmation in the form.
3. Check the result and the transfer status separately. A successful production test stores approval in this workspace. Repeat for the other workspace if needed. Transfers still require APEX_ONEDRIVE_ENABLED=true. A test without approval keeps transfers off in that workspace. A failed verification clears the workspace's verified state, as in 0369.

If the drive, certificate or administrative identity changes, reopen the settings page and recheck the folder. If you cannot independently verify the folder, leave production approval off.

## What the check does

The production test still requires a valid certificate, application authentication, access to the exact Apex root and both direct workspace folders on the configured drive, and the existing parent isolation check. A visible outside item or an incomplete parent check blocks approval. The adapter makes the existing read-only ID request for the supplied outside item last. A successful read blocks production.

The original direct HTTP 403 path remains available. The only additional accepted response is HTTP 404 with the exact Graph error.code of itemNotFound on that final request. For this response the server requires explicit production approval and an administrator's independent confirmation for the matching folder ID. The settings page carries a server signature bound to the workspace, administrator, application, drive, Apex root and certificate. A bare 404, an error message mentioning itemNotFound, another error code, a stale target or a saved approval alone cannot establish isolation. The administrator supplies the independent evidence of existence and location. The app cannot determine those facts from a 404.

The audit records the operator, time, workspace, boundary result and a digest of the confirmed drive and item IDs. No provider message, raw outside ID or outside content is saved as evidence. No folder permissions, upload paths, recovery behavior or ordinary file error handling change. There are no new background requests or scheduled checks.

## Deployment and verification

Use the existing Stage 2 App Spec and normal PRE_DEPLOY job. Keep the current secrets, bindings and grants. There is no new migration, setting or backfill. Existing valid 0369 approvals retain their configuration binding. For a rollback, deploy the prior complete 0369 release against the same schemas. Only 0370 can perform a fresh approval using the confirmed 404 result.

Local checks used disposable PostgreSQL databases, temporary credentials and simulated Microsoft token and Graph responses. The paired PRE_DEPLOY migration and read-only checks passed without schema changes.

- 86 application checks passed, including the 403 and confirmed 404 paths, false and missing confirmations, incorrect folder IDs, different administrators, changed credentials and drives, restricted accounts, disabled transfers, test secrets, parent pagination, errors in positive checks, malformed 404 responses, timeouts, ordinary document reads, separate workspace state and audit records.
- Chromium verified the controls in both workspaces, including clearing a confirmation on edit and switching between production and testing. Opening settings made zero Microsoft requests. A successful simulated production check with a cold token, a single parent page and no retries made one authentication request and eight Graph reads, including exactly one outside probe. The 403 and confirmed 404 runs used the same number of requests.
- Additional authenticated HTTP checks in Sierra Life covered CSRF enforcement, missing or mismatched confirmation, a message-only 404, accessible outside items and the valid production case.

No live Microsoft tenant, production database or DigitalOcean cutover was used. The live folder and grant must be verified by the administrator.
