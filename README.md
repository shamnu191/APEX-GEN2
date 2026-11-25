# APEX GEN2 0223

Complete two-workspace application based on the latest APEX 0222 DigitalOcean-compatible package. This complete package is prepared for the existing DigitalOcean App Platform deployment or local development; no actual deployment or database change was performed. Read [START_HERE.md](START_HERE.md) for local setup and [DIGITALOCEAN_UPDATE_0223.md](DIGITALOCEAN_UPDATE_0223.md) for the production release checklist.

- Create Auto Allocation has Back to Operations Modules and Upload Excel. The nested upload page contains the template and both percentage strategy fields.
- Excel targets use the shared stock planner, FEFO, Review & Book, drafts and canonical booking. Item can be resolved automatically from PO Number and Line Number. Shortfalls remain explicit and block confirmation.
- One normalized strategy follows upload, recalculation, provisional exports, saved drafts and booking. Committed exports retain their original snapshot. Legacy Excel drafts request a strategy without replacing their identity or saved targets.
- Existing Expired Return, expired-stock clearance, physical Inventory exports, indefinite manual Holdings, Sales response deadlines, ASN Booking and other modules remain included.

No new schema migration or runtime dependency is introduced. Healthcare retains its selected migration history at `20261125_0222_expired_return`; Sierra Life retains its independent history at `life_0011_proposal_terms`. Healthcare `DATABASE_URL` uses `defaultdb`; Life `SIERRA_LIFE_DATABASE_URL` uses the separate `apex_sierra_life` database.

Existing DigitalOcean configuration and startup files are preserved, with their reference instructions in [DIGITALOCEAN_DEPLOY.md](DIGITALOCEAN_DEPLOY.md) and [DIGITALOCEAN_UPDATE_0223.md](DIGITALOCEAN_UPDATE_0223.md). Packaging does not modify a database or deploy the application.
