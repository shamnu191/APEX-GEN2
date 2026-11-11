# APEX GEN2 0153 compact development source

This package contains the same operational application as the full 0153 ZIP.
It is a packaging-only change, not a new application or database migration.

## Included

- Independent Healthcare and Life application source, routes, services and models.
- All UI templates, static assets, vendor libraries, branding and Excel/PDF code.
- One root application, launcher, configuration example and current setup guide.
- All 293 files in the original migration checksum manifest, plus the
  archived compatibility sources. Nothing was stamped, reset or rewritten.
- Current `tests153/` verification source and its required synthetic Factory fixture.
- Intercompany integration support, operational tools and existing deployment files.

## Omitted

Historical test/verification/validation suites, superseded release notes, historical
implementation reports and old diagnostic launchers. The full 0153 archive retains
this historical reference material. All business code and both copies of required
static assets remain independent and unchanged.

## Verification for this compact package

- 1937 required source/asset/configuration files compared byte-for-byte
  with the original archive.
- All 293 migration checksum entries verified.
- 1102 retained Python files parsed for syntax.
- Existing project-owned absolute import dependencies checked; the current tests'
  Factory fixture remains included.
- Final ZIP CRC and every packaged file checked against the prepared content.

The browser and database checks described in IMPLEMENTATION_REPORT_0153.md were
performed for the earlier full 0153 build. They were not rerun for this source-only
repackaging. This task did not connect to, alter, migrate or reset any database.

## Use

Extract into a fresh folder. Put your existing `.env` beside the root `RUN_APEX.bat`
and `run.py`. Follow START_HERE_0153.md and run `RUN_APEX.bat --check`.
If both database schemas are already current, repackaging requires no migration.
No credentials, virtual environment, database data or generated test evidence is
included. Use the same existing Healthcare and Sierra Life databases.
