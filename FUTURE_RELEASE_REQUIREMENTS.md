# Permanent APEX GEN2 release requirement

Every future complete APEX GEN2 application ZIP must retain `APEX_UPDATE.bat`, `tools/update_apex.py`, `apex_runtime/safe_update.py`, their safety tests, and current startup guidance.

Preserve existing populated Healthcare and Life databases and independent histories. Verify targets and migration sources, back up and verify both databases before applying a pending update, require explicit confirmation, use the existing reviewed forward migration mechanism, verify both workspaces, and start only after success. Refuse writes after backup/validation failure. Never reset, stamp, downgrade, skip revisions or merge databases automatically. Preserve DigitalOcean's independent migration-job process. Report actual test scope, not unperformed tests.
