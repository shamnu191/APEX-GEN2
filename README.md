# APEX GEN2 0224

Complete two-workspace application based on the APEX 0223 DigitalOcean-compatible release. Suitable for local development and for an authorized DigitalOcean deployment after verification; nothing has been deployed. Read [START_HERE.md](START_HERE.md) for local setup, and [DIGITALOCEAN_UPDATE_0224.md](DIGITALOCEAN_UPDATE_0224.md) for production-release precautions.

- Minimum PO Coverage is a booking eligibility threshold. Excel Qty to Book is the original target and ceiling. A partial allocation that meets the threshold can be booked for its actual reviewed quantity.
- Review Eligible Lines keeps skipped lines visible while allowing eligible selected lines to proceed. Original targets, proposed quantities, exact physical sources and the selected strategy are preserved in drafts and audit history.
- Batch displays group by canonical PO line, Item and normalized printed Batch Number. Multiple Batches counts distinct printed batches. Conflicting MFG/EXP values are identified explicitly.
- Current-page, proposed and committed allocation reports contain PO Line Allocation, Batch Allocation and Location Allocation. Batch rows aggregate matching sources; Location Allocation retains every original source and receipt identity. All three totals must reconcile.
- Confirmation retains canonical PO/stock validation, FEFO, locking, reviewed-proposal comparison, idempotency and existing Booking services. Committed reports use saved booking allocations.
- Existing Expired Return, expired-stock clearance, physical Inventory exports, indefinite Warehouse/Operations Holdings, Sales response deadlines, ASN Booking and other modules remain included.

No new schema migration or runtime dependency is introduced. Healthcare retains its selected migration history at `20261125_0222_expired_return`; Sierra Life retains its independent history at `life_0011_proposal_terms`. Healthcare `DATABASE_URL` uses `defaultdb`; Life `SIERRA_LIFE_DATABASE_URL` uses the separate `apex_sierra_life` database.

Existing DigitalOcean configuration and startup files are preserved, with reference instructions in [DIGITALOCEAN_DEPLOY.md](DIGITALOCEAN_DEPLOY.md) and [DIGITALOCEAN_UPDATE_0224.md](DIGITALOCEAN_UPDATE_0224.md). Packaging does not modify a database or deploy the application.
