# APEX GEN2 0368 · Permanent OneDrive attachments

24 December 2026 · Based on 0367 DigitalOcean

## DigitalOcean build hotfix

A Docker image must validate release inputs without production credentials. The
original 0368 gate imported the document registry during `--source-only`, which
loaded workspace configuration and stopped when the runtime-only SECRET_KEY
was absent. This corrected distribution separates source validation from
application imports, checks permanent document source files without executing
them, and preserves full document registration checks in the runtime PRE_DEPLOY
and web startup gates. Keep SECRET_KEY and all database/OneDrive credentials in
their existing runtime scope. No App Spec, migration revision or business
behavior changes are required for this hotfix.

The exact Docker source-only command was run with a clean production/cloud
environment (no SECRET_KEY, database URL, Microsoft credentials or other
runtime secrets); both source histories passed. This does not certify a live
deployment or Microsoft connection.

## HTTPS document settings hotfix

Document Storage Settings previously returned Referrer-Policy: no-referrer.
The HTTPS CSRF guard can reject its Test Connection, folder selection and Save
POSTs before any Microsoft request, showing the generic account/record error.
Use the same-origin policy already used by APEX authentication screens for
this interactive page only. CSRF token and same-origin verification, workspace
and administrator authorization, and no-referrer protection on file and API
responses remain enforced. Reopen Document Storage Settings after deployment
to obtain the new response header and a current session token. No Microsoft
permission, certificate, database revision or environment change is part of
this hotfix. Real tenant connectivity remains a separate test.

## Release decision

The application and additive database upgrade can be installed with OneDrive disabled. **Keep APEX_ONEDRIVE_ENABLED=false until the real tenant checks and production certificate approval are complete.** This package contains no Microsoft credentials or live storage identifiers. It makes no changes to Entra, Graph permissions or the deployed App Platform configuration.

### Existing deployment

1. Back up and rehearse the two databases together. Preserve the existing DigitalOcean app, attached databases, signing keys, session settings, upgrade capacity and Stage 2 configuration. Deploy the contents of this complete release at the repository root. Preserve the reviewed repository trigger. The included App Spec is a merge policy. Uploading it as a replacement could remove live settings.
2. Use the existing PRE_DEPLOY job with APEX_AUTO_MIGRATE=true only there. Run `python -m deploy.predeploy_gate --migrate --require-pairing`. It verifies the two targets and rollout compatibility, serializes upgrades and applies the independent Healthcare revision `20261224_0368_documents` and Life revision `life_0053_documents`. Both Healthcare profiles carry the same revision. The job reconciles declarations locally after migration. It makes no Microsoft requests or folder changes.
3. Web startup stays read only with `gunicorn --config gunicorn.conf.py run:asgi`, port 8080 and APEX_AUTO_MIGRATE=false. Validate /readyz and /healthz. Let the platform route to the healthy replacement and drain the old workers. During the first rollout avoid posting legacy Life evidence through old tabs. After drain, reopen the affected screens for new controls. A 0367 tab attempting to post a private document to a 0368 server receives a retirement response.
4. If the deployment fails, keep the prior instance running. Investigate the failed gate and retry the normal job. Do not stamp, reset or downgrade the databases. For a code rollback, disable document transfers, preserve the mappings and files, and restore the previous 0367 image with the same secrets and both expanded databases. Its old forms have no OneDrive awareness. Suspend attachment work while rolled back. The forward release reads the same metadata again.
5. The public policy in `deploy/app.yaml` keeps the optional keys in comments. Existing settings take precedence. On a private administrative host with doctl installed, run `python -m deploy.app_spec check`. To verify an exported full private spec use `python -m deploy.app_spec merge --live /private/current.yaml --output /private/candidate.yaml --service SERVICE_NAME --job JOB_NAME` with the actual names and a new protected output path outside the source. This validates and writes a local candidate only. Review the diff. No repeat YAML upload is required on an existing conforming Stage 2 installation.

## Runtime settings and first connection

Use the existing single-tenant company application, its application permission Files.SelectedOperations.Selected and its write role on Apex only. Keep the exact existing Apex/Sierra-Healthcare and Apex/Sierra-Life folders. No delegated account login or extra tenant consent is needed for the APEX client. The administrator should independently check the app grant list and direct user access. An outside-folder denial test alone cannot prove the absence of a separate grant on an unrelated folder.

Check the effective **web RUN_TIME** settings in App Platform. Retain existing app-level values without adding service overrides. Keep all credentials encrypted, out of build logs, Git, tickets and browsers. The offline merge checks for duplicate or shadowed values, incorrect scope, incomplete methods and unencrypted secrets. This does not verify masked values remotely.

| Binding | Purpose |
| --- | --- |
| APEX_ONEDRIVE_ENABLED | Defaults to false. Both a matching administrator approval and true are needed to transfer files. |
| APEX_ONEDRIVE_TENANT_ID | Existing directory ID |
| APEX_ONEDRIVE_CLIENT_ID | Existing single-tenant application ID |
| APEX_ONEDRIVE_DRIVE_ID | Drive containing the authorized root |
| APEX_ONEDRIVE_ROOT_FOLDER_ID | Existing Apex folder item ID |
| APEX_ONEDRIVE_CERT_THUMBPRINT | Matching public certificate thumbprint, SHA-1 display or SHA-256 |
| APEX_ONEDRIVE_CERT_PFX_B64 | Encrypted secret containing the base64 password-protected PFX |
| APEX_ONEDRIVE_CERT_PFX_PASSWORD | Separate encrypted secret with the PFX password |

Provision exactly one method. For the optional PEM method, remove both PFX settings and use APEX_ONEDRIVE_PRIVATE_KEY as one encrypted runtime secret holding the RSA private key and its matching leaf certificate in PEM. Keep the thumbprint. For an explicitly approved short-lived disabled integration test only, omit all certificate settings, set APEX_ONEDRIVE_ALLOW_TEST_SECRET=true and use the encrypted APEX_ONEDRIVE_CLIENT_SECRET instead. This method cannot activate transfers. Remove test credentials after testing. Certificate keys must be RSA of at least 2048 bits. PFX and PEM are loaded in process memory. The token cache is per application process.

1. In Healthcare open **Admin Control → Document Storage Settings**. In Life open **Administration → Document Storage Settings**. Run **Test Connection** in each workspace with the production approval box clear. This checks application authentication, the exact Apex root, both children, listing access and explicit denial on the parent. A successful test identifies the active workspace folder. An inconclusive denial, wrong root or unsupported Graph behavior must stop activation. Check the assignment and effective scope with the Microsoft administrator. Do not broaden permissions.
2. The testing certificate was reported to expire **24 June 2027**. It is for testing only. Before live use provision an organization-approved certificate on the same application. Upload only the public certificate in Entra. Update the matching encrypted runtime pair and thumbprint together. Restart the replacement instances with those settings and repeat the tests. Rotate before expiry by adding and verifying the next certificate first. Revoke the old credential only after old instances drain and the replacement works. A certificate, tenant, client, root or drive change invalidates the stored approval.
3. Each workspace administrator must explicitly attest production approval during a successful test for that workspace. An unchecked retest clears that workspace's approval. A failed test also disables its approval. The software cannot decide organizational certificate approval. Retain the false switch until the live review is complete.
4. Browse the folders using the picker. **Create folder** writes immediately after explicit confirmation. **Save** sets the mappings together for that group. Explicitly choose one base under the workspace, then a child for each type. For example choose Invoice, then Invoice/POD and Invoice/GR. An intentionally shared child is allowed. Changing the base clears draft child choices for explicit reselection. Existing documents retain their original identities and destinations. Changes affect future uploads. Folder names shown in settings are the last validated paths. Use the picker to confirm a remote rename.
5. Set the switch to true only after authorized verification and production approval. Wait for the updated runtime to roll out. With controlled records in both workspaces confirm upload, downloaded bytes, preview, blocked second upload, administrator deletion, recovery, and denied cross-workspace access before general use. Disable the switch if any check fails. No production tenant or cutover test was performed during packaging.
6. Limit direct storage access according to company policy. Apply organizational retention, file scanning and data handling controls. Keep existing retention holds. After administrative setup is complete, review and remove temporary Graph Explorer delegated Files.ReadWrite and, if unused, Files.Read grants. Keep the separate APEX folder grant.

## Using attachments

Healthcare includes Invoices, Sales PO, Purchase Orders, Generated GL, ASN Booking, Delivery Requests, Shipments and Warehouse Receipt. The shipment and receipt controls use their actual shipment records. Life includes Sales Orders, Material Requirements and Dispatches. The Life controls stay in Documents and evidence. Legacy evidence remains in place for historical download. New files use OneDrive only. Production, QA, release, Excel import, templates and other temporary file processing stay separate.

Open **Attachments** on the selected record. Each program field lists its own choices. Administrators can create additional types under the generic attachment group and change the sort order, name, enabled state, destination, permitted extensions, per-file size, permissions, required status and naming. A type can be deactivated without losing prior files. View, preview, download and upload rules further restrict existing record permissions. Eligible editors can upload one file per empty slot. Maximum size is 32 MB in Healthcare and 8 MB in Life. The default is 8 MB. Valid formats are PDF, PNG and JPEG. The default stored name is the authorized record reference plus the type and extension. A collision stops the upload.

Required types apply prospectively to **Confirm documents** on record attachments or **Record delivery** on Life dispatches. Confirmation records an audit event. It does not post an invoice, grant GR, issue stock or approve a business transaction. Existing delivery proof requirements still apply. A linked GL must have its attachments explicitly cleared by an authorized administrator before permanent GL deletion. No business delete triggers a remote file deletion.

Uploads pass through a bounded ASGI document executor with two slots per worker. This keeps Microsoft credentials and session capabilities off the browser and allows server-side validation before transfer. Temporary buffers spill to automatically closed temporary storage. Plan temporary disk and database connection capacity for both serving releases. Browser progress covers sending the file to APEX. The verification phase covers Microsoft transfer and content checks. An interrupted transfer may already have finished. Refresh only that record before trying again. Busy responses require a later retry. There is no document polling.

**Recovery** — always start with the original record and selected type. Refresh if an operation was interrupted. An uncertain outcome retains the occupied slot, including during the ten-minute operation lease after an abrupt process stop. An administrator can recover an exact staged upload or retry removal. Check the original file, type, record and retention authorization before confirming Remove. APEX verifies ownership and content and uses conditional removal. Keep changed, moved or access-denied files locked until the original can be verified. Only after independently investigating an actual missing file should an administrator choose **Exception recovery → Verify missing**. This checks the original ID, folder and names before releasing the slot. A single error never releases it. No scan, automatic cleanup or public sharing link is used.

## Future releases

Declare each persistent field once in its submodule's `permanent_uploads.py` using the shared Field and Module definitions. Provide immutable module, field and option keys and retain the same database owner and authorization resolver. Use the generic field for administrator types. A catalog callback returns stable authorized BIGINT IDs and labels. Run registry reconciliation in the workspace transaction when a dynamic catalog changes. Additional hosts can use the Module blueprints tuple. Render the shared Attachments button with data-doc-group and the exact data-doc-id in the authorized record view. New fields and choices on an existing owner require no migration. A new owner table requires its own reviewed BIGINT foreign key and resolver. Never create an independent file handler or infer a type from a filename.

Increment the release number for a changed manifest. PRE_DEPLOY upserts the registry and retires removed entries without deleting them. Startup checks manifest and registered rows. An older release cannot retire entries declared by a newer release. Changes to an existing technical key must never repurpose its identity. Keep this integration, the deployment contract and its package checks in subsequent builds.

## Verification evidence

The following checks used synthetic data on a disposable pair of local PostgreSQL databases, an ephemeral certificate and a Microsoft transport simulator. The browser exercised the application with Gunicorn 26 and Chromium 158. No customer data or credential is included.

| Local check | Observed result |
| --- | --- |
| PRE_DEPLOY over the 0367 pair | One independent additive revision per database. The first registry initialization exposed an argument collision. After correction, retry registered 34 Healthcare and 12 Life module, field and type rows. Repeating the gate wrote zero registry changes in both. |
| Compatibility and identity | The 0367 read-only gate accepted the expanded pair. The 0368 startup gate confirmed the two contracts, reciprocal pairing and actual registry entries. |
| Authentication | Invalid password, missing password, multiple methods, wrong thumbprint and expired test certificates were rejected. The simulator verified the signed client assertion. Access to the parent blocked activation when simulated as allowed. Rotation invalidated the old approval. |
| Registration | Eight Healthcare groups and three Life groups appeared. A transactional later revision exposed a new unconfigured field and option, kept separate IDs for matching labels, retained mapped IDs after a rename, preserved links on retirement and ignored the older revision. |
| Invoice browser and service | POD and GR went to separate selected folders. A new POD retained its original filename and received INV-0001_POD.pdf. Preview, byte comparison, confirmed deletion and corrected upload passed. One of four competing submissions succeeded. An identical retry returned the original ID. A second replacement, wrong content, missing mapping, ordinary user removal and view-only upload were rejected. |
| Failure handling | Destination change retained the prior link. A name collision, simulated outage, partial response loss, failed removal, ambiguous deletion and external disappearance retained the expected slot protection. Explicit recovery and subsequent reuse passed. |
| Metadata | Three attachment openings yielded six document queries in total, one connection-state and one joined metadata read per opening, with zero Microsoft requests. One explicit content action used one simulated content request. |
| Life browser and scope | Shared login 6001 mapped to local actor 1. Fixed a purchasing ownership filter on the document route by applying a read-only customer-order scope during Life record resolution. Verified creation and selection of the base and child folder, save, upload, download and administrator removal. Revocation of the line membership blocked the same record. Cross-workspace access and a missing CSRF token were rejected. |
| Administrator types | Added a required Life type in the running system. An older record stayed optional. A new eligible record failed confirmation while empty and succeeded after upload. The file was readable after rename and deactivation. Invalid confirmation and removal replay were rejected. |
| Packaging | The Stage 2 policy passed offline schema validation with doctl. Synthetic wrong-scope, unencrypted, missing and shadowed bindings were rejected. |

Remaining live checks include the real App Platform runtime scopes and encrypted bindings, certificate acceptance, selected-folder write and parent denial, Microsoft upload session and redirect behavior, real tenant retention, Microsoft throttling, load and rolling cutover. The full matrix of business states, roles, file sizes and interrupted transfers across every record screen was not exercised. No live verification, deployment or production activation is implied.

