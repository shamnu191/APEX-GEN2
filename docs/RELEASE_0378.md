# APEX GEN2 0378 · Invoice remarks, document requirements and Transfer Out verification

This release builds on APEX_0377_DigitalOcean_CMDOR.zip. The invoice workbook layout and official Transfer Out PDF are unchanged.

## Invoice Excel upload

In Healthcare Invoicing, separate remarks with a comma in the existing Remarks cell. A remark can contain a hyphen or line break. Put the remarks on any of the invoice's rows. Preview counts each new remark once per invoice and counts repeated nonempty entries as ignored. Blank fragments do not count. The first spelling wins. Previously edited and removed text stays protected. The rule applies to Excel only. The existing financial line checks run separately.

## Document Storage Settings

Review the action shown for each document field in each workspace. Enabled allows uploads. Required applies to records from the field's effective date at the specified confirmation. Turning off Required releases the requirement. Disabling a type turns off both uploads and the requirement. Existing files and history remain available. The server checks current policy when confirming. Refresh the affected document controls if settings change during review.

- Check existing choices before rollout. A previously unchecked field that was always enforced by code now follows the saved setting. No new destination or tenant is assumed.
- In Healthcare, receipt evidence and damage evidence have separate checks. Only a receipt that reports damage can require damage evidence. Review the separate Inventory damage setting. The destruction form serial number remains mandatory. Confirm Documents continues to apply to document workflows. Invoice checks respect the applicable POD or GR stage and the Direct Customer restriction.
- In Life, configure Dispatch document for dispatch and the delivery evidence fields for recording delivery. If a dispatch document is required, the operator can open the prepared load, upload its document and confirm dispatch. Preparing a load does not itself issue stock. The old dispatch environment switch no longer overrides the saved setting.
- In Healthcare, set the folder for Transfer Out → Signed Transfer Out Verification before using uploads. The new type starts enabled and optional. To make a new field mandatory, verify its destination first and wait for older application instances to drain. Optional files can be skipped when storage is unavailable.

## Signing a Transfer Out

Download the verification PDF for each transfer in review, obtain signatures and upload the signed PDF or scan in the corresponding section. Check the reference, source locations and quantities before confirming. Changing the reviewed stock or destination requires a matching sheet. Each transfer in a combined posting has its own reference and attachment. The saved transfer retains the original quantities after a return. The same section supports authorized upload, removal and replacement from history.

APEX verifies the active file and its association with the review. It rejects the unmodified generated blank PDF. The operator must check signatures and the contents of scanned pages. There is no automated handwriting or signature authentication.

## DigitalOcean deployment and rollback

Use the existing Stage 2 App Spec, GitHub deployment, stable secrets and paired PRE_DEPLOY job. Keep APEX_AUTO_MIGRATE enabled only for that job. No new environment values or manual migration steps are needed. The normal gate checks both databases. Healthcare advances from 20261226_0376_asn to 20261226_0378_checks in both supported migration profiles. The additive change creates transfer_verifications and a nullable file association. Life retains its independent migration history. Keep web startup read-only. Confirm readiness and check the new settings in both workspaces before requiring additional documents.

For code rollback, keep the additive schema and any signed files. Never downgrade or stamp the history. A 0377 application does not enforce new 0378 document controls. Pause affected confirmations if those controls are mandatory while older code is serving.

## Local verification

- Ran the migration path from 0377 on an isolated PostgreSQL pair with synthetic records. Both 0377 on the upgraded schema and 0378 returned HTTP 200 for readiness and liveness. Both template sets compiled.
- Imported the INV-001 and INV-002 example. The three lines and single line remained separate with three and one remarks respectively. The first preview counted four repeats. The repeat import added zero and ignored eight. The sample invoice totals including VAT remained SAR 345 and SAR 115. Also checked remarks-only uploads, existing and removed text, blank parts, line breaks, case, a 100-row repeat and invalid input.
- Exercised enabled, required, optional, disabled, effective-date and stage conditions, including skipped storage, policy changes during review, missing evidence and positive versus zero damage. Checked Healthcare receipt and damage guards and Life dispatch and delivery evidence guards at service level.
- Tested a manual split of 30 PCS and 20 PCS across L4 and L5, invoice-based transfer and two-transfer confirmations from bookings and ASNs. Checked proof association, direct submission without proof, changed quantities, duplicate submissions, saved history, access restrictions, removal and replacement. Verified a 25-row, three-page A4 sample with repeated headings. Checked the two-sheet controls in Chromium with simulated responses, including disabling confirmation when a required copy is removed.
- File tests used simulated storage responses. No production data, live OneDrive operations, hosted DigitalOcean cutover, physical signatures or complete live warehouse and factory journeys were used. Confirm folder access and run a signed test transaction with approved disposable data in the target environment.

