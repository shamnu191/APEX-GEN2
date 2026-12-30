# APEX GEN2 0394 · Tasks and Modules

This release continues APEX_0393_DigitalOcean_CMDOR.zip. It applies to both Sierra Healthcare and Sierra Life, including the same pages in the installed app.

## What changed

- Pressing M or Shift+M leaves Modules alone. Open it with the Modules button. Ctrl/Cmd+K, Escape and launcher navigation keep their existing behavior.
- The creator sees **Assigned to** and the current recipients. A recipient sees **Assigned by** for their own assignment. Shared recipients appear separately in details with **You** first. Self-assignment uses the creator presentation. Team viewers keep their existing presentation.
- Choose **Add files** below Request details. Selecting or dropping files adds them to the same list. A draft stays local until the task is saved. Discarding it sends nothing. New attachments to a saved task start immediately.
- Each file has a separate status and retry. The queue sends one file at a time per task desk, including when the user changes selected tasks. The task is already saved if any file fails. Use **Retry** on that file. Keep the page open while the queue runs. Unsent local files do not survive closing the browser.
- Existing document controls still accept file drops without an extra prompt. Existing one-file limits and Excel import behavior are unchanged.

## Enabling attachments

In each workspace, use **Document Storage Settings → Tasks** to choose the base folder and Task attachment destination under the approved workspace folder. Save the permitted formats, size and access settings. Existing OneDrive configuration and other folder mappings are retained. No destination is guessed. Tasks can be created without files before configuration or during an outage. Required is disabled for Tasks.

OneDrive names start with the official task reference followed by a space, hyphen, space and the original filename. Collisions use a numbered suffix before the extension. Task permissions and document policy both apply. Uploads require an editable task. Removal uses the existing administrator or owning submodule editor check, an exact file confirmation and verified deletion. Exceptional recovery remains administrative. Former participants with historical access only can see files verified by the handoff time. A transfer still awaiting publication does not become visible to a former recipient.

## Deployment

Keep the existing DigitalOcean App Spec and use the normal paired PRE_DEPLOY job. It adds the task_attachments table and its indexes independently in each database and registers the optional Tasks field. Healthcare local and cloud share revision 20261230_0394_task_files. Life uses life_0056_task_files. No existing document constraint is dropped. No backfill, new environment variable, manual database change or replacement App Spec is needed. A code rollback to 0393 leaves the additive tables and document links intact. Open the Tasks page again after cutover to load the new controls.

## Verification

- Applied both forward migrations and verified pairing on a disposable PostgreSQL pair. The 0393 read-only gate then accepted both newer schemas and the newer document registry. The 0394 readiness endpoint returned 200.
- Tested the task desk in Chromium on desktop and mobile, including simulated standalone display. Checked the Modules key behavior, typing, keyboard navigation, assignment names, full view, one and multiple recipients, self-assignment, team view and updates after reassignment. Checked the browser controls in light and dark modes.
- Authenticated accounts exercised both workspaces with different Life and central user IDs. Tested creating with no files, duplicate creation tokens, multi-selection and drop, discard, correction, same-name collisions, per-file failures, retries, task switches, opening saved files, download, removal, unauthorized access, cross-record attempts and a handoff during upload.
- The local web server can refuse simultaneous heavy uploads. The desk now queues files. Also tested concurrent same-name submissions through the ASGI adapter. Verified separate names, replay without duplicate posting, recovery after lost transfer and rename responses, and restriction of former recipients. Tested disabling the optional type and rejecting an attempt to make it mandatory.
- An existing single-file ASN slot accepted one file and rejected a second. Invoice controls were checked with a simulated document API. Document operations used a simulated OneDrive adapter with real local application routes, PostgreSQL, content validation and audit records.

No live Microsoft tenant was accessed. Actual destination grants, OneDrive writes, remote names, preview, download, deletion and recovery require verification with authorized disposable files after configuration. No physical PWA installation or live DigitalOcean cutover was performed.
