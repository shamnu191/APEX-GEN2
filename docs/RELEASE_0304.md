# APEX GEN2 0304 — release details

This is the next complete application after the supplied Build 0303 ZIP. It includes both production workspaces, their frontend and backend, the new cache policy/engine, forward migrations, Excel template and existing DigitalOcean configuration. Prior Sales PO, allocation, invoice, access, deployment and performance changes remain part of the complete application.

## The three permanent rules

| Rule | Build 0304 behavior |
| --- | --- |
| Centralized database | One application and shared login; Healthcare uses `DATABASE_URL` / `defaultdb`, Life uses `SIERRA_LIFE_DATABASE_URL` / `apex_sierra_life`. Sessions, transactions, identities and Alembic histories remain separate. Signed intercompany communication remains intact. |
| Permanent identities | New remark text keys and cache revision/staging records have BIGINT primary keys and appropriate BIGINT foreign keys. Business IDs are preserved and serialized as exact strings. Local reconciliation uses permanent IDs and stable dataset/query/control identities. |
| Performance review | Cold/warm reads, SQL count/time, response bytes, CPU, memory, browser storage and write-tracking overhead were measured. Deferred revision flushing prevents the cache-clock deadlock identified during concurrency verification. See `PERFORMANCE_0304.md`. |

## Actual business-data cache

The common cache stores requested, authorized business records and display snapshots in IndexedDB. It covers the actual installed registry in both workspaces through explicit read policies; it is not limited to preferences or dropdowns. The coverage appendix lists all 50 Healthcare and 39 Life submodule entries and their associated reads.

Trusted-device settings retain the existing profile workflow. Capacity choices are 10, 25, 50, 100, 250 and 500 MB; the default is 50 MB. Usage reflects retained data, and the selected capacity is a maximum. Metadata-indexed eviction and browser quota checks bound storage. No ERP-wide preload occurs at login, and application workers do not retain a complete per-user business cache.

Live authorization, shared/local user identities, workspace/database identity, schema, dataset and exact committed query isolate windows. A previously successful signed window can return 304 without rebuilding its register. Changes use stable-ID deltas where possible; complex projections and HTML refresh the affected bounded window. Nine reviewed detail serializers can prove an unchanged record through indexed change history. Another user's changes are detected through server revisions and opt-in watched reads.

Cross-module invalidation derives from committed source dependencies. A successful transaction tells the current device which dependent windows to discard, while database revisions inform other users. Rollback publishes no change. Own-user presentation changes are detected without invalidating another user's cache. Active offer deadlines also participate in revision checks even before the expiry worker writes a status.

Security and operation-token forms, temporary import capabilities, binary exports, unknown policies/fields and oversize/unbounded responses remain online. Selected Delivery Request details retain their mandatory expiry/hold-release hook on every original request. Non-administrators and record-scoped reads wait for exact window authorization before exposing a saved body. All transaction validation remains in PostgreSQL; no offline writes or unvalidated write queue exists.

The former Sierra Life handler that forcibly disabled all cache routes has been removed. Its current independent identity, workspace entitlement and normal endpoint guards remain active. Actual signed SSO, independent cache revisions and signed permission revocation were verified.

## Smart filters and Auto Allocation

Common facet services now support metadata-only cascades in the eligible existing controls across both workspaces. Draft changes preserve unrelated values, retain compatible selections and cancel outdated requests. Completed cached option windows can be reused; missing scopes use bounded authorized metadata queries. Partial windows are not presented as a complete search. Existing historical text/snapshot classification searches remain text searches; no artificial master records or identities are created.

The Choose POs selection screen includes:

1. Schedule Date — the existing single range widget, with no separate Schedule To control.
2. Include Overdue.
3. Area.
4. Facility Name.
5. Tender Type.
6. Item Type — independent multiple selection from Item Type Master, with Select All and Clear.
7. Item.
8. PO Search.

Opening Auto Allocation and choosing Choose POs display controls and lightweight metadata only. The prompt is “Select filters and press Enter or Search to load matching demand.” No demand, stock, batches or saved plans load automatically. Prior cached demand is not restored into a new working screen.

Search or Enter commits the current filter scope. Selection, expansion, calculation and redistribution use that scope, while changed draft filters require synchronization before allocation actions. A parent PO with several Item Types contributes only matching eligible lines. Bounded “All except” menus retain eligible records outside the visible menu rather than silently narrowing the selection to the first page. Selecting POs reuses the returned selection index instead of re-querying demand.

Choose POs and Excel Upload retain FEFO, shelf life, PO Coverage Target, initial distribution, small-line completion, area priority, item limits and earliest-due redistribution. Saved plans load only on explicit selection. Save still requires a positive allocation, and only positive lines enter saved/pending booking lists. Confirmation revalidates current stock and commitments. Displayed coverage remains current allocated quantity divided by operational open quantity, with zero allocation displaying an empty bar and 0%. The internal coverage-target rule is unchanged.

## Invoice stage filters

The main Next Action control now uses one authoritative grouping in `invoices/reference_workflow.py`:

| Main filter | Existing canonical detailed statuses |
| --- | --- |
| Pending ASN | `reference_missing`, `missing_delivery_date`, `asn_rejected` |
| Pending GR | `gr_pending` |
| Pending Proforma ASN | `proforma_missing`, `proforma_rejected` |
| Pending RGR | `ready_rgr`, `rgr_awaiting_approval`, `rgr_rejected` |
| Pending Marketplace | `ready_marketplace`, `marketplace_submitted`, `marketplace_rejected`, `submission_limit` |
| Pending Hospital Upload | `awaiting_upload`, `awaiting_hospital_approval`, `hospital_upload_rejected` |
| Pending NUPCO GR | `nupco_gr_pending`, `nupco_gr_rejected` |
| Pending NUPCO Invoice | `ready_invoice_upload`, `invoice_upload_rejected` |
| Pending POD | `pod_pending` |
| POD Received | `pod_received` |
| Pending Payment | `payment_pending`, `partially_paid` |
| Paid | `paid` |
| Review Required | `review_required` |

Each category exposes the applicable stages: RGR, ASN, normal Marketplace with applicable Marketplace ASN, Hospital and Direct Customers. All Invoices combines the applicable stages without duplicate labels. Cancelled and Deleted remain separate. Detailed decisions and status colors in cards, details and Status Update remain intact; Invoice Excel View calculations and mixed PO routing remain unchanged. Previously saved detailed filter values normalize to their main group before the first committed search.

Equivalent invoice view preferences no longer cause an automatic write on every module opening. The frontend compares normalized settings; the invoice-specific backend preserves the current version for an identical valid payload. True changes still use the existing writer and audit, and stale versions retain their conflict response.

## Invoice Excel remarks and remark management

Invoice Update Excel includes optional Remarks. A workbook containing Invoice Number and Remarks can make a remarks-only update. Different normalized texts against the same permanent invoice become independent remarks; repeated lines, uploads, confirmation retries and normalized duplicates do not create repeats. Blank cells do nothing.

The BIGINT `invoice_remark_text_keys` relation records immutable per-invoice normalized text identities. Migration backfill includes retained historical remark text. Editing or deleting a remark preserves its prior identity as a deduplication tombstone, so replaying an earlier workbook cannot silently restore it. Excel never deletes remarks.

The existing Remarks area now offers Edit beside Delete for authorized original authors. Editing uses the same permanent Remark ID, preserves the original author and creation date, rejects blank text, and records the previous text, editor and modification time in history. Optimistic edit conflicts retain the entered draft. Existing legacy-author and permission restrictions remain enforced.

After create, edit or delete, the client updates only the affected Remarks area and cache. Selected invoice, filters, pagination, scroll position and unrelated item/workflow controls remain in place. Other authorized users receive the change through revision watching. A remark does not independently alter invoice workflow, money, payment, stock or Sales PO commitments.

## Migration and deployment

From a fully migrated Build 0303 database:

| Workspace | Forward revisions | Final head |
| --- | --- | --- |
| Healthcare, local or cloud history | `20261210_0304_invoice_remarks`, then `20261210_0304_business_cache` | `20261210_0304_business_cache` |
| Sierra Life | `life_0019_business_cache` | `life_0019_business_cache` |

Use the retained reviewed local update flow or `python -m deploy.predeploy_gate --migrate` in the already approved DigitalOcean PRE_DEPLOY job. Keep the job's existing migration opt-in and environment configuration. Web startup does not apply migrations. Source checks preserve all historical migration hashes and validate the new frozen helpers. The database gate checks real tables, constraints, indexes and trigger state, including the initially deferred commit flush.

The complete Healthcare cloud chain, local Healthcare chain and Life chain were applied in isolated PostgreSQL verification. The actual two deployed databases were not accessed, migrated or reset while preparing this ZIP. The existing signed pairing, cloud secrets, uploads, backups and deployment settings remain operational configuration outside this source artifact.

No new runtime dependencies, service, authoritative database or background worker are required. Use `START_HERE.md` and `DIGITALOCEAN_DEPLOY.md` for the established update commands. Keep the cache flush constraint deferred in normal business traffic; externally forcing it immediate preserves accuracy but forfeits deferred lock ordering and coalescing.

## Verification scope

Actual PostgreSQL tests covered allocation, invoice remarks, normalized upload retries, edit/deletion history, cache revisions/deltas, permission revocation, source isolation, pending staging, rollback/savepoints and concurrent opposite-order writes. Real Chromium covered the allocation interface, IndexedDB, page initialization, stale request handling, selected-invoice preservation and live Invoice/Excel workflows. Separate Life checks used real shared login, PKCE, signed SSO and signed grant synchronization.

`PERFORMANCE_0304.md` gives measured values and boundaries, including cold-cache overhead and cases that were not faster. `BUSINESS_DATA_CACHE_0304.md` documents policies, exclusions, registration and all installed submodule entries. Production code and operational documentation are included; tests, temporary verification scripts, debugging files, sample data and runtime fixtures are excluded.
