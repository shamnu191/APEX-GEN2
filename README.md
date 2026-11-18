# APEX GEN2 0190 — Complete standalone application update

Start with **START_HERE_0190.md** for the local update and separate reviewed
Healthcare and Life migrations. This complete release continues from the
complete APEX 0189 application delivered in this conversation.

This update implements all three requested features together:

- Mandatory Manual / Automatic numbering on Procurement's final Create PO page,
  exact historical values and concurrency-safe automatic numbering.
- Independent Sierra Life Factory PO numbers, with the original Healthcare
  number retained and displayed as Customer PO Reference.
- A reproduced Accept/Reject HTTP 503 defect fixed at its source, with durable
  decision/outbox commits, department scope and customer approval for changed
  quantities, dates and conditions.

The existing Aurora header, workspace switcher, Modules launcher and no-sidebar
layout remain. One application continues to use two separate PostgreSQL
business databases: Healthcare through `DATABASE_URL`, and Life through
`SIERRA_LIFE_DATABASE_URL`. No third business database or direct cross-database
business write is introduced.

- `IMPLEMENTATION_REPORT_0190.md`: implementation, investigation, actual
  validation and explicit limits.
- `docs/verification_0190/Factory_HTTP_Investigation.md`: original/fixed HTTP
  evidence, sanitized tracebacks and local reproduction instructions.
- `tests/README_0190.md`: PostgreSQL, signed integration, workbook/PDF and
  browser tests, with disposable database restrictions.
- `RELEASE_MANIFEST_0190.json`: source provenance and complete package hashes.
- `MIGRATION_FILES_SHA256.json` and `MIGRATION_CLOUD_FILES_SHA256.json`:
  authoritative migration integrity manifests.

Configure product departments and team access in Life Factory → Order Request
→ Department Routing before confirming previously unassigned lines. Existing
numbers, decisions and line assignments remain intact. Department configuration
never confirms quantities.

Existing operational tools and all historical migration files are retained.
Older release documents remain historical; use the 0190 guide for this update.
This package was prepared and tested locally. No deployment or Git push was
performed.
