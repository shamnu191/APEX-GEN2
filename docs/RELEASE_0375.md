# APEX GEN2 0375

This release continues APEX_0374_DigitalOcean.zip. It changes attachment removal and adds Stock Adjustment exports in Sierra Healthcare and Sierra Life.

## Attachments

An editor may remove an existing file uploaded by another user when the editor has View and Edit for its owning submodule, access to that record and visibility of that document type. Existing administrator access is preserved. Recover Upload, Verify Missing and Document Storage Settings remain administrator operations.

The confirmation identifies the record, document and file. It expires after ten minutes and is bound to the signed-in user, workspace, record, field, document type, file and stored version. A change of permissions, file or operation state requires a fresh check. Reopen a previously loaded 0374 panel if its confirmation has expired.

APEX verifies the registered OneDrive object and content before removal. The slot stays occupied until removal is confirmed. For an uncertain outcome, refresh the panel and choose Retry removal when available. If the operation still cannot be confirmed, ask an administrator to review the original file and location. Retrying an already verified deletion can reconcile its outcome without deleting a second object. APEX retains document events for the request, verification and outcome.

Sales order attachments in Life use the order's current stage and production line access. Healthcare checks the original receipt or direct damage record and the specific evidence field. The read-only Damage Reports view does not grant independent editing rights. Warehouse Receipt editors can manage the evidence on their authorized receipts, including damage evidence. Direct damage entries use Damage and Samples permissions. Removing a mandatory file displays Replacement required. Replacing it does not repost the business transaction. New submissions still require their verified evidence.

An Invoicing editor may remove an earlier POD after the invoice reaches GR. Upload eligibility still follows the saved status. Direct Customer invoices retain POD only. Removing a file does not alter the invoice status.

## Stock Adjustment

Export Excel on the register includes all matches across pages, with the active search, status and pending-approval scope. The details action exports the displayed request. Both use the signed-in user's current workspace and record scope.

The workbook contains one row per location change. Each represented status has its own sheet. Approved rows use the linked movement's actual old and new quantities. Pending Approval and Rejected show the saved proposals. Each date comes from the linked receipt, with blank cells for unknown dates. An empty result provides headings only. Codes and batch numbers remain text. Healthcare retains its whole-unit ledger and Life retains decimal raw-material quantities.

## Deployment

Use the existing Stage 2 App Spec and paired PRE_DEPLOY job. Preserve both database connections, service settings, signing keys, workspace sessions and OneDrive configuration. This release adds no database revision, environment variable or manual approval step. The application uses Healthcare revision 20261225_0374_warehouse and Life revision life_0053_documents. Keep the existing readiness gate and drain settings. To roll back the code, redeploy 0374 with the same bindings and unchanged database histories.

## Verification

Local checks used a paired disposable PostgreSQL installation, authenticated accounts, Chromium and a simulated OneDrive transport. No production data or remote OneDrive objects were modified.

- Checked all ten Healthcare and three Life document groups against the installed access catalog. Exercised administrators, editors and viewers, changes to access and field visibility, cross-submodule denial, cross-record and stale confirmations, and concurrent removal. Confirmed editors could remove another user's file while administrative recovery and settings stayed restricted.
- Exercised invoice POD removal after GR, GR replacement, Direct Customer restrictions, Item Master, receipt and damage evidence, a Delivery Request and a Life sales order. Checked required evidence before removal, after removal and after replacement. The receipt and damage records, invoice status and stock activity remained intact.
- Simulated a changed OneDrive version, failure before deletion, lost response after deletion and failed absence verification. Checked reserved slots, recovery, replacement and audit attribution. Metadata display did not request document content.
- Compared filtered exports of 25 requests and 51 location lines per workspace across pages. Verified individual downloads, a three-location request, separate dates on identical batch numbers, approval-only scope, rejected proposals, and revised approval figures of 80 to 60 where the proposal had been 100 to 80. Confirmed that export left movements and decisions unchanged.
- Reopened Excel output and checked headers, worksheet names, filters, frozen row, text codes, dates, blank dates and numbers. Tested nine-place decimals in the shared writer for both applications and with an approved Life raw-material adjustment. Healthcare's existing BIGINT adjustment columns cannot store fractional parts.
- Compared receipt history and the individual document service under separate receipt and report grants. Read-only report access did not permit removal. Confirmed that the Life viewer saw no removal or recovery controls and that the Life editor could remove the file and access the replacement control.
- Ran PRE_DEPLOY and the read-only paired database check locally. Both schema contracts, signed pairing and the document registry passed. Both health endpoints returned HTTP 200.
- Live DigitalOcean traffic cutover, production OneDrive credentials and actual remote deletion were outside the local checks. The deployment configuration and original OneDrive client are unchanged.
