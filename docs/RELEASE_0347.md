# APEX GEN2 0347

19 December 2026 · Sierra Life Production Studio and Healthcare Operations

## Deploying from 0346

Use one normal push of this complete tree to the existing deployment branch if GitHub auto-deploy is enabled. Keep the installed Stage 2 App Spec, both PostgreSQL bindings, encrypted keys, session settings, worker count and routing. The packaged app.yaml is the validated deployment policy used by the merge command. Its source entries disable triggers by default to avoid accidental deployments. Preserve the existing live trigger settings. Do not upload this policy over a private full specification.

1. Record the active deployment, commit and coordinated recovery points for both databases. Confirm the serving build already supports expand-v1. A site still serving original strict 0343 needs the one-time compatibility transition in the [deployment guide](../DIGITALOCEAN_DEPLOY.md).
2. The existing PRE_DEPLOY job runs `python -m deploy.predeploy_gate --migrate --require-pairing`. Keep automatic migration enabled only there. It checks the pair, histories and integrity, serializes migrations and verifies both targets. Web startup remains read-only. A failed check stops promotion. Correct the cause and retry the same source without stamping revisions.
3. Confirm the candidate reports HTTP 200 on /healthz and /readyz, X-APEX-Rollout 0347 and X-APEX-Schema-Protocol expand-v1. Wait until Active and old instances have drained before starting the new production controls or removing an ASN. Keep drain 60 s, termination grace 180 s and Gunicorn graceful timeout 135 s. Check login continuity, both workspaces, authorized records, stock totals and outstanding signed messages.
4. To roll back before new workflows are in use, restore the verified 0346 application deployment with the expanded schema intact. Older clients do not understand parked runs, saved drafts or new QA state. If those controls have already been used, suspend affected writes, finish or reconcile active runs and holds with 0347, and prefer a forward repair. Avoid an older client for new stock or QA decisions. Never downgrade tables or reset migration history in place.

Healthcare adds 20261219_0347_gl_archive after 20261217_0345_notes in each migration profile. Immutable GL link snapshots retain the original IDs and reference the audit event. Trigger checks require the deletion audit, cancelled unissued lines and removal of the booking before commit. The reviewed SQL is pinned in the source policy and its installed triggers are verified. Life adds life_0051_studio after life_0050_remarks with nullable fields for clock, queue, draft and inspection state. Each workspace has its own session and transaction. No existing revision changed.

A later upgrade can skip intermediate application releases, for example 0350 to 0360, if the destination includes the complete migration chain and every intervening change meets the running schema contract. The job applies pending revisions in order. No per-release environment marker or repeated App Spec upload is needed. Unknown histories, incompatible changes or missing capabilities still block promotion.

## Operating changes

- Sierra Life Production and Quarantine use the approved inline artwork, live order and location data, and the existing stock, QA and signed synchronization services. Preview is read-only. Use explicit Start, Pause, Resume, Return to queue or Switch. Returning keeps the original issued materials. Drafts do not change stock. Update starts blank, Finish proposes the remaining balance. A completed output enters controlled Quarantine. Release sends only the approved quantity to Pending Allocation.
- Documentation review is an inspection result. Document submission is disabled for production batches, including release. Previously attached documents remain downloadable to authorized users. Other evidence targets and Excel imports remain available.
- The Healthcare ASN register has a compact right preview. The schedule preview and Full Details keep their full metadata. In Full Details the pencil corrects a number on the same header. Delete ASN is separate from cancellation and requires a fresh review, full line access and cancel authority. It releases eligible commitments, archives linked GL history and returns an accepted source request for warehouse revision. Protected documents must be corrected through their normal processes.
- Both workspaces keep the centered launcher, tabs and profile preference. Use the sun or moon beside Quick Modules settings. Loaded sibling tabs receive the preference without navigation. The production scene retains its original dark artwork in both themes.

## Verification on disposable databases

The source was APEX_0346_DigitalOcean.zip. The PostgreSQL 17 pair was local, with synthetic records and a separate frozen 0346 restore. No customer data or production deployment was used. The application was exercised through the combined Flask entry point in Chromium. The standalone reference was also opened at desktop and phone widths.

| Check | Observed result |
| --- | --- |
| Migration overlap | Cloud PRE_DEPLOY and pairing succeeded from the restored 0346 pair. Both 0347 and 0346 subsequently passed their database gates, with both old histories reporting verified forward compatibility. Both builds served authenticated Healthcare benchmark requests against the expanded pair. |
| Web lifecycle | Two local Gunicorn ASGI workers booted on the restored pair. Liveness and readiness returned 200. Six additional readiness reads returned 200 in 1.9–6.4 ms. SIGTERM exited cleanly, including a starting worker. The local run used development bindings. |
| Production | Queued multiple approved lines. A pause survived reload and fresh login. Posting while paused returned 422. Saved and reopened a draft. Cancelling a switch preserved the current run. Switching away and back retained one issue of 5,000 material units. For a 1,000-unit order, 300 good plus 20 waste left 680. Finishing 680 gave 980 good, 20 waste and zero remaining. A stale repeat failed. |
| Simultaneous submissions | Two overlapping start requests and two overlapping multi-batch postings each produced one success and one stale response. A duplicate batch number was blocked. Separate batches of 60 and 40 reached Quarantine. Waste of 10 created no stock. The requeued balance was 890. |
| QA | The 64 standard-result combinations were exercised against the ORM release guard with historical evidence flags. Only three passes qualified. Added inspection, failed retest, independent hold, stale approval and mixed release via rejection checks passed. From 300 quarantined, 200 released and 20 rejected left 80, with 200 awaiting allocation. Concurrent rejection posted once. A separate rejection was also confirmed through the browser with release hidden. |
| Uploads | All 19 literal file input declarations from 0346 were retained, including the conditional shared evidence form. A direct batch upload returned 403. A prior batch file downloaded byte-for-byte. A separate work-order image was validated, submitted and downloaded. The ASN Excel template, preview, apply and filtered export returned successfully. Existing XLSX assets were unchanged. |
| ASN number | The GL-linked correction kept the ID. A normalized duplicate returned 400, unchanged input caused no change and two competing edits produced one success. Stale and unauthorized requests failed. Full metadata remained on the schedule preview and was absent in the compact context. A corrected reference was searchable in GL. |
| ASN removal | A forced late failure retained the parent, two commitments of 100 and the GL link. On retry the two booked quantities became zero and each PO line returned to 1,000 available. Original link snapshots remained. The number was reused under ID 302 instead of 2 and replay against 2 failed. An attached invoice blocked removal by name. A second test returned an accepted two-line request to Warehouse revision. |
| Navigation | Checked desktop and 390 px phone layouts, both themes, active filters during theme change, persistence after login, tabs shown and hidden. The main content inset measured 7 px. Switching between loaded tabs made zero requests in both workspaces. Checked the Home, production, QA, ASN, request and schedule views. |
| Delivery lists | Exact request search returned one matching row in each list. Page two returned ten rows in all three queues. The pending ASN filter found the reused number and exported the matching header. Empty Pending Celiac, delivered, returned and closed filters rendered. Five parallel authenticated reads returned 200. |

Run `python -m verification.regression_0347` with the application dependencies to repeat eight offline checks. These include the result matrix, holds, quantity limits, picker eligibility, identity normalization, replay digest, assets and profile parity. For deployment checks use `python -m deploy.app_spec check` with doctl and the two source-only gate profiles. The packaged policy passed the pinned schema and doctl 2.19.0 schema-only validation. The release builder checks the extracted ZIP.

## Delivery measurements

Matched local runs used an administrator and an authorized staff account on the same PostgreSQL pair with 300 requests, 300 ASN headers and 600 booking lines. Default filters and ten-row pages were used. The comparison preceded removal of the separate request-linked test booking. Each row shows 0346 → 0347 in milliseconds. First means the first visit in that browser session. Repeat reopened the same route. Client time is from list response headers to first visible card including transfer, frame layout and browser scheduling. Detail time starts at selection and ends at the detail response headers. All runs made one list request and one selected detail request. Separately, the shell could request assets, a layout preference or an initial badge.

| User | Page | Visit | Usable list | Client time | First detail |
| --- | --- | --- | ---: | ---: | ---: |
| Admin | My requests | First | 2061 → 861 | 546 → 464 | 619 → 679 |
| Admin | My requests | Repeat | 858 → 575 | 577 → 450 | 412 → 430 |
| Admin | Warehouse requests | First | 909 → 693 | 673 → 555 | 1655 → 1164 |
| Admin | Warehouse requests | Repeat | 897 → 678 | 692 → 573 | 559 → 407 |
| Admin | Delivery Schedule | First | 2263 → 708 | 338 → 265 | 1246 → 1294 |
| Admin | Delivery Schedule | Repeat | 1766 → 701 | 489 → 349 | 586 → 570 |
| Staff | My requests | First | 1487 → 674 | 549 → 579 | 349 → 324 |
| Staff | My requests | Repeat | 675 → 671 | 396 → 534 | 439 → 273 |
| Staff | Warehouse requests | First | 582 → 741 | 319 → 626 | 463 → 311 |
| Staff | Warehouse requests | Repeat | 657 → 685 | 355 → 533 | 592 → 1693 |
| Staff | Delivery Schedule | First | 1923 → 630 | 344 → 293 | 559 → 795 |
| Staff | Delivery Schedule | Repeat | 1491 → 698 | 344 → 383 | 557 → 713 |

The following ranges combine both roles and visits. Durations are milliseconds. SQL includes queries issued by authentication and access checks. Pool records measured acquisition wait. Template records Flask rendering. Peak SQL is the slowest individual statement per request. No long lock wait was logged for these reads. Deliberate concurrent writes in the separate race test did queue for the normal transaction lock.

| Page | Build | Request | Server | SQL calls | SQL time | Pool | Template | Peak SQL |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| My requests | 0346 | List | 247–1464 | 31 | 49–1029 | 0–32 | 14.7–66.2 | 21–883 |
| My requests | 0346 | Detail | 201–466 | 35–36 | 43–120 | 0 | 13.2–132.8 | 17–78 |
| My requests | 0347 | List | 72–343 | 28 | 25–159 | 0–19 | 13.2–51 | 7–65 |
| My requests | 0347 | Detail | 153–503 | 35–36 | 42–118 | 0 | 9.1–132.5 | 16–81 |
| Warehouse requests | 0346 | List | 183–279 | 31 | 32–70 | 0–0.7 | 16.3–25.1 | 17–35 |
| Warehouse requests | 0346 | Detail | 347–1520 | 36–37 | 103–217 | 0–0.4 | 14.2–38.7 | 35–159 |
| Warehouse requests | 0347 | List | 86–131 | 28 | 21–43 | 0 | 19.6–30.8 | 5–10 |
| Warehouse requests | 0347 | Detail | 195–1521 | 36–37 | 56–110 | 0–0.1 | 8.1–19.2 | 19–35 |
| Delivery Schedule | 0346 | List | 1121–1906 | 23 | 930–1542 | 0–0.1 | 15.2–46.9 | 910–1522 |
| Delivery Schedule | 0346 | Detail | 357–973 | 45–46 | 128–247 | 0–0.3 | 0.8–96.2 | 37–81 |
| Delivery Schedule | 0347 | List | 290–423 | 24 | 121–171 | 0 | 20.6–31.3 | 88–152 |
| Delivery Schedule | 0347 | Detail | 382–1057 | 45–46 | 164–351 | 0–0.1 | 0.9–104 | 56–190 |

PostgreSQL spent 1,169.84 ms on JIT compilation in a 1,198.39 ms baseline schedule plan. The schedule list and workbook now suppress JIT for their read transaction only. The extra list SQL command sets that local option. Request lists share a materialized visible-line query and group the labels together. They resolve the expensive final-delivery status expression for the visible accepted and completed records. Deadline handling and live authorization remain in place. The warehouse and requester page queries still load the selected detail separately. The duration of individual detail loads varied. The staff Warehouse repeat and some schedule previews were slower, so these samples do not establish a uniform speedup.

The original schedule workbook took 32.08 s and 6,142 statements. The final full run after removal of the second test ASN took 11.10 s and 120 statements for 598 child lines. The workbook uses the permanent booking key for streaming deduplication. Two repeat exports matched, and the optimized workbook matched each sheet cell for cell. Compared with 0346, the only removed business rows were the two deliberately deleted lines and their parent. Timings are samples from a shared local test host.

## Checks still needed at the target site

- The live App Spec, actual trigger settings, database capacity, session continuity across an App Platform replacement, overlap of background workers, routing drain under production load and production-scale recovery were not tested. Retain the existing five-minute recovery policy and event-driven workers.
- The restored pair used the cloud migration profile. The local profile received source validation. An independent full installation from an empty local database, a one-sided fault during this release and every historical database variant were not rehearsed.
- Exercise additional role and warehouse combinations, actual pending Celiac cases, end-to-end requester and warehouse decisions, every affected downstream document type and a corrected GL rebooking on representative site data. The report does not certify every legacy attachment, import, custom table layout, browser or animation frame. Validate the original site's line assignments, printed forms and device-specific appearance.
