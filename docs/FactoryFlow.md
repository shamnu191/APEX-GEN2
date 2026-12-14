# APEX GEN2 0319 factory setup

Keep one application and the existing two databases. From a fully migrated 0318 pair, apply the four forward Life migrations `life_0030_raw_inventory` through `life_0033_material_refresh`. Healthcare remains at `20261213_0318_inventory`. Earlier installations apply their existing intervening migrations in order. Preserve the existing accounts, mappings, keys, document store, signed queues and verified Factory transition.

Before upgrading, keep backups of both databases and rehearse against an isolated pair. Use the existing migration profile. For DigitalOcean, retain the PRE_DEPLOY command `python -m deploy.predeploy_gate --migrate` and its job-only `APEX_AUTO_MIGRATE=true`. See [DigitalOcean configuration](../DIGITALOCEAN_DEPLOY.md).

For a local installation, inspect and preview each database through the existing database tool. Keep preview files outside the application directory. Supply the actual reviewed digest when applying a preview.

```shell
python -m deploy.predeploy_gate --source-only
python tools/database.py healthcare status
python tools/database.py life status
python tools/database.py healthcare preview --file ../hc-0319-schema-review.json
python tools/database.py life preview --file ../life-0319-schema-review.json
python tools/database.py healthcare apply --file ../hc-0319-schema-review.json --confirm HEALTHCARE_PREVIEW_SHA256 --expected-database defaultdb
python tools/database.py life apply --file ../life-0319-schema-review.json --confirm LIFE_PREVIEW_SHA256 --expected-database apex_sierra_life
python -m deploy.predeploy_gate --check --require-pairing
```

Use the existing [pairing procedure](PAIRING_REPAIR_0305.md) only if pairing is missing or incorrect. Preserve a completed Factory transition. New or previously unverified installations follow the existing transition audit, plan and validation commands before applying their reviewed plan. Deployment alone does not repair an unresolved ownership conflict.

Prepare the following before a factory pilot.

1. Grant the appropriate Life View/Edit permissions and assign existing active staff under **Master Data → Factory Teams**. One person may belong to several lines. Operational line restrictions apply to Administrators too.
2. Grant **Save & Activate BOM** and Quality release authority to the responsible users in Factory Teams, alongside their applicable module permissions.
3. Check the existing raw suppliers, warehouses and locations. Add actual raw materials with their authoritative stock units, using manual entry or the existing Raw Materials Excel template.
4. Check automatically synchronized **Finished Products**. Resolve any source identity conflict. Set the product's net content, unit and production line, enter each ingredient once, and use **Save & Activate BOM**.
5. Check the opening balance first. Use **Inventory → Direct Entry** or **Inventory Excel upload** once for each missing receipt, with the existing Inventory permission. Confirm exact quantity/UOM, batch, physical location and receipt date. Eligible raw stock becomes usable after its required physical placement; no separate Raw Lots receipt or raw Quality release is required. Genuine holds, flags, expiry and restricted ownership remain enforced. Finished products still require quarantine and manual Quality release. Configure line calendars only where used.
6. For pre-upgrade approvals, use **Operations → Sales Orders → More actions → Link previous approvals** with an authorized Factory administrator. Review the resulting PO and separate schedule rows. The action processes up to 100 source orders at a time.
7. Review existing internal procurement requests and placed supply. Preserve submitted purchasing commitments and investigate surplus. New incoming requests and BOM calculations create shortage demand only.
8. Create a pilot Healthcare PO, review it under **Life → Operations → Order Requests**, and follow the [operating sequence](FactoryFlow-Operations.md).

Home keeps existing customization. On trusted devices, the Business Data Cache setting targets 10 GB by default, saves records progressively and displays its effective browser quota. Smaller explicit settings and disabled caching remain available.

Use isolated data for verification. Check changes in each workspace, concurrent submissions, partial production and receipt, and the signed acknowledgements. The included [0319 release verification](RELEASE_0319.md) reports the actual isolated PostgreSQL tests and measured performance. Site-specific stock balances, permissions, Quality evidence and live notification delivery require the site's own validation.

For recovery, preserve the failed pair and any subsequent transactions. Restore a matched pair of backups with its matching application and private configuration to reviewed targets. Do not change database identities or stamp migration revisions to bypass readiness. Older coverage and verification documents are historical references for their stated builds.
