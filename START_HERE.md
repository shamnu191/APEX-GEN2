# Local setup and update — APEX GEN2 0255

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
.venv\Scripts\python.exe tools\database.py healthcare preview --file healthcare-0255-preview.json
.venv\Scripts\python.exe tools\database.py life preview --file life-0013-preview.json
```

Review each local database identity, pending revisions and its returned `sha256`. Healthcare head is `20261202_0255_notice_state`, after `20261202_0254_ship_invoice`. Life head is `life_0013_notice_state`, after `life_0012_stock_lifecycle`. Keep the existing Healthcare local/cloud migration profile; never switch an applied lineage. These additive revisions extend existing notifications and account checkpoints without copying business transactions or removing history.

Replace each confirmation placeholder with that workspace preview’s exact hash:

```bat
.venv\Scripts\python.exe tools\database.py healthcare apply --file healthcare-0255-preview.json --confirm HEALTHCARE_PREVIEW_SHA256 --expected-database defaultdb
.venv\Scripts\python.exe tools\database.py life apply --file life-0013-preview.json --confirm LIFE_PREVIEW_SHA256 --expected-database apex_sierra_life
.venv\Scripts\python.exe tools\database.py healthcare verify
.venv\Scripts\python.exe tools\database.py life verify
.venv\Scripts\python.exe tools\reconcile_notifications.py healthcare
.venv\Scripts\python.exe tools\reconcile_notifications.py life
RUN_APEX.bat
```


Start locally with RUN_APEX.bat or python launch_apex.py. Only apply migrations reported as pending by the reviewed workflow above. Reconciliation commits at most 100 source records for one recipient in each batch, resumes from saved account checkpoints if interrupted, and sends no historical email. Rerunning it after completion is safe. Normal startup, page loads and notification-count requests never run this reconciliation. The existing maintenance loop handles newly authorized users and date-based pending changes in bounded batches.

The approved universal workbook is available from Operations → Invoicing → Upload Excel → Download Approved Template. Existing Sales POs with no recorded currency retain that unknown value during upgrade. Authorized Staff can enter the actual PO Currency through Edit PO, with an update remark; invoice preview identifies any missing source values before confirmation. Issued invoice snapshots remain unchanged.
