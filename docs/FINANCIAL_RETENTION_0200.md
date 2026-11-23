# Financial retention evidence — Healthcare 0200

The new one-action reset includes invoices and related business financial transactions. There can be statutory requirements to preserve original ledgers, tax invoices, payment history, credit notes or their legally required archives. This application **does not determine legal compliance**.

When at least one invoice exists, `retention_0200.verify_retention_evidence` prevents reset until it can inspect a private, checksum-verified archive and a current, independently authorized retention review. This is additional to the mandatory fully restored Healthcare database backup.

Set app configuration `HEALTHCARE_FINANCIAL_RETENTION_MANIFEST` to the **private absolute path** to a JSON manifest outside the APEX application. The manifest must remain accessible only to the service account, and its referenced archive must not be a symlink, public resource or world-readable file. These files must never be bundled with a release, stored under static or sent to the browser.

Manifest structure (non-secret placeholders; **NOT** actual compliance evidence):

```json
{
  "workspace": "healthcare",
  "database_instance_id": "YOUR_VERIFIED_HEALTHCARE_INSTANCE_UUID",
  "scope_version": "0200.1",
  "approval_reference": "YOUR_AUTHORIZED_APPROVAL_REFERENCE",
  "archive_reference": "YOUR_SECURE_ARCHIVE_REFERENCE",
  "authorized_reviewer": "AUTHORIZED_REVIEWER_IDENTIFIER",
  "reviewed_at": "2026-11-21T12:00:00+03:00",
  "legal_retention_reviewed": true,
  "archive_path": "/PRIVATE/APPROVED/FINANCIAL_ARCHIVE_PATH",
  "archive_sha256": "SHA256_OF_THE_ACTUAL_ARCHIVE"
}
```

Use real independently reviewed values, not these placeholders. The review must be no older than 30 days and must apply to the particular reset scope. The application verifies field structure, target identity, private file properties, archive size and SHA-256, not the legal quality/completeness of the archived records. Organizations must also independently test restoration and verify local financial-record retention obligations. If a lawful archive cannot be established, do not execute the destructive reset.

**Important:** `HEALTHCARE_FINANCIAL_RETENTION_MANIFEST` is *not* an authorization bypass and cannot replace fresh Admin authentication, impact review, the restore-verified whole-Healthcare backup or typed confirmation.
