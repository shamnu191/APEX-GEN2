# Local verification support

The release report at the project root records the checks actually executed for 0151. This directory contains test-only central identity provisioning used by the Life regression adapter. Neither application imports this directory during normal operation.

Use disposable, loopback PostgreSQL databases cloned from a verified local test installation. The Life adapter deliberately requires database names containing `0151` and ending `_test`. Do not point test fixtures at normal business databases: the tests create synthetic users, orders, receipts, invoices and stock.

For integration tests, run the Healthcare test server and Life test server with distinct session secrets, matching federation/envelope keys, correctly paired database identities, and their respective URLs. Tests that need to provision central synthetic identities use a subprocess launched from the Healthcare source directory. That is test fixture setup, not cross-application runtime imports. Only the test harness environment has both test database URLs; each running app still uses only its own URL.

After installing each application's requirements and configuring the disposable test environment, the regression commands used were:

From `SIERRA_HEALTHCARE`:

```bat
".venv\Scripts\python.exe" -m pytest --confcutdir=tests/delivery_workflow_0132 tests/delivery_workflow_0132 -q
".venv\Scripts\python.exe" -m pytest --confcutdir=tests/sales_quantities_0117 tests/sales_quantities_0117 -q
".venv\Scripts\python.exe" -m pytest --confcutdir=tests/partial_import_0115 tests/partial_import_0115 -q
```

From `SIERRA_LIFE`, while the authenticated Healthcare test service is running:

```bat
".venv\Scripts\python.exe" -m pytest --confcutdir=tests/independent_0151 tests/independent_0151 -q
```

The final Life test file includes both the 63-test adapted workflow/quantity set and the additional one-test partial Excel protocol check. Tests use synthetic identity tokens from the central test fixture; they do not copy password hashes. Historical test suites for the earlier single-process workspace architecture are retained for provenance and are not all valid acceptance commands for the new boundary.

Repeat the browser acceptance scenarios in the root report against disposable fixtures: central grants/revocation, actual animated switching, all registry entries, Factory PO/quantity decision/readiness/dispatch/physical receipt, interrupted delivery and lost acknowledgement, independent business record creation, and blocked Life Admin URLs. Inspect both databases and the source outbox/receiver inbox instead of assuming that a rendered confirmation means both sides committed.

Generated XML/logs/screenshots, test session tokens and populated test databases are intentionally not shipped.
