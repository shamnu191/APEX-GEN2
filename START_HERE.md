# Local setup and update — APEX GEN2 0251

Use this complete application in a clean folder. Preserve your existing local configuration and user uploads. Apply pending migrations using the existing independent database histories. No production deployment is included.

## Configuration

Use your existing local `.env` configuration. Safe configuration templates are included; credentials and signing keys are not.

- Healthcare: `DATABASE_URL` → local PostgreSQL database `defaultdb`.
- Sierra Life: `SIERRA_LIFE_DATABASE_URL` → separate local PostgreSQL database `apex_sierra_life`.
- Keep the existing `SECRET_KEY`, intercompany signing configuration and migration profile appropriate for your database's existing history.
- Do not merge databases, recreate them or change an applied migration history.

Use your existing Python environment or `SETUP_APEX.bat` / `requirements.txt` to prepare one.

## Apply the independent local migrations

Stop the local APEX process. From the extracted `APEX_GEN2` folder in Windows Command Prompt:

```bat
.venv\Scripts\python.exe -m apex_runtime.migration_integrity
.venv\Scripts\python.exe tools\database.py healthcare status
.venv\Scripts\python.exe tools\database.py life status
.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0251-preview.json
.venv\Scripts\python.exe tools\database.py life preview --file life-0012-preview.json
```

Review each local database identity, pending revisions and its returned `sha256`. The included Healthcare head is `20261201_0253_invoice_remarks` in the separate local/cloud histories, following the 0249 invoicing and DRQ revisions, 0250/0251 DRQ revisions, and 0252 VAT review. The independent Life head is `life_0012_stock_lifecycle`. Use the correct existing migration profile; never switch an applied lineage. Rehearse the forward-only schema/data changes on restored copies before production.

Replace each confirmation placeholder with that workspace preview’s exact hash:

```bat
.venv\Scripts\python.exe tools\database.py healthcare apply --file healthcare-0251-preview.json --confirm HEALTHCARE_PREVIEW_SHA256 --expected-database defaultdb
.venv\Scripts\python.exe tools\database.py life apply --file life-0012-preview.json --confirm LIFE_PREVIEW_SHA256 --expected-database apex_sierra_life
.venv\Scripts\python.exe tools\database.py healthcare verify
.venv\Scripts\python.exe tools\database.py life verify
RUN_APEX.bat
```


Start locally with RUN_APEX.bat or python launch_apex.py. This build retains the existing independent migration histories. Only apply migrations reported as pending by the reviewed workflow above.
