# APEX GEN2 0304 — measured performance and verification

Measured on 10 December 2026 using isolated PostgreSQL 16.2 databases and real Chromium. These are local controlled measurements, not DigitalOcean production, WAN latency, or a capacity forecast. No production credentials, business data, QA programs or synthetic records are included in this release.

## Data and methods

The allocation/API fixture contains 36,000 Invoice Lines, 12,000 Sales PO Lines, 600 POs and 600 items. The separate invoice/Excel fixture contains 36,020 Invoice Lines and 3,602 invoices. Both include permanent IDs larger than JavaScript's exact integer range. Cache endpoints were exercised through actual Flask authentication, endpoint permissions and PostgreSQL. SQLAlchemy statement events measured query count and cumulative database execution; wall and process CPU clocks measured application work; process peak/resident measurements were sampled separately from browser storage.

Browser engine tests used real IndexedDB and Chromium with 36,000 records across 900 bounded windows. Those engine tests used a controlled HTTP fixture, not database-backed server performance. Live Invoice UI/Excel and independent Life backend verification used the actual database/application. Measurements from these different fixtures are not presented as one interchangeable benchmark.

## Actual PostgreSQL cold and warm reads

Cold means the first requested business window has no usable local receipt; warm means the same authorized query has a current signed receipt. Authentication and current permissions are still checked on every warm response. Unchanged reads return HTTP 304; response body bytes are zero, but headers and authorization traffic remain.

| Read | Wall ms, cold → warm | SQL, cold → warm | DB ms, cold → warm | Body bytes, cold → warm | App CPU ms, cold → warm |
| --- | ---: | ---: | ---: | ---: | ---: |
| Allocation filter options | 177.54 → 15.85 | 21 → 18 | 148.37 → 6.71 | 19,895 → 0 | 31.34 → 9.91 |
| Committed allocation demand | 183.20 → 14.68 | 28 → 19 | 116.93 → 4.95 | 3,648 → 0 | 70.63 → 11.46 |
| Invoice Register | 301.52 → 10.78 | 20 → 12 | 155.44 → 2.83 | 64,051 → 0 | 151.09 → 8.99 |
| Invoice detail | 313.23 → 10.92 | 25 → 12 | 92.07 → 3.03 | 44,148 → 0 | 228.75 → 9.03 |

Each warm read executed zero Invoice Line, booking or Transfer Out ledger calculations. The allocation path also checks the next active offer deadline with the existing status/expiry index, so a clock expiry cannot be hidden by an unchanged table revision.

A changed allocation window after a separate-session cancellation transferred 2,278 bytes in the tested case. A deadline-only change, without any database write or status update, rejected the prior 304 receipt and returned a 1,290-byte delta. These sizes depend on the changed records and query window.

An independent 36,000-line register fixture measured median live uncached/cold-cache/warm-cache times of 104.18/101.12/11.44 ms. Its SQL counts were 15/20/12 and database times 61.47/48.01/3.90 ms. The cold cache response was slightly larger (51,598 versus 47,824 bytes), including safe string identities and cache metadata. Its changed window transferred 3,013 bytes. Cache validation adds work to small cold requests; the benefit is reuse on subsequent authorized reads.

## Targeted changes, before Build 0303 → after Build 0304

The same committed PO search in the allocation fixture changed from 3,765.57 to 81.54 ms, from 61 to 6 SQL statements and from 67,309 to 3,636 response bytes. Database time changed from 2,207.39 to 54.86 ms and application CPU from 2,945.71 to 30.72 ms. Lightweight filter options changed from 183.19 to 101.24 ms, with five SQL statements reduced to one. These are query-service measurements, separate from the full authenticated API table above.

The independent Remarks mutation no longer rebuilds invoice financial, workflow, stock and register projections. Separate-process, five-request warm medians for actual remark saves were:

| Metric | Build 0303 | Build 0304 |
| --- | ---: | ---: |
| Wall time | 550.2 ms | 13.0 ms |
| SQL statements | 24 | 10 |
| Database execution | 97.1 ms | 5.6 ms |
| Response body | 29,891 bytes | 556 bytes |
| Application CPU | 472.6 ms | 7.4 ms |
| Peak process memory | 205.1 MiB | 170.3 MiB |

The optional trusted-device commit notification additionally performs a bounded pending-source lookup inside a savepoint. It never reloads a business register. This notification path was separately verified against the final database schema.

There is no claim that the uncached Invoice Register itself became faster. In the independent mutation benchmark its SQL count and payload remained unchanged; sampled uncached medians were 87.4 → 97.2 ms for the register and 550.0 → 588.5 ms for grouped Pending GR. The shared runner showed timing variance. The measured register gain comes from validated cache reuse, not a rewritten ledger calculation. An existing first personal table-layout request also showed approximately 5.5–6 seconds in live browser checks; it was retained as an identified limitation, not hidden in the cache statistics or changed as unrelated functionality.

## Actual browser module opening

The final Invoice measurement used real password login/workspace selection, Chromium and the current Healthcare Flask component with 36,020 Invoice Lines and 3,602 invoices. Both openings displayed ten actual invoice cards and used the production navigation loader. The warm opening showed the authorized inert cached preview before validation completed.

| Measurement | Cold business cache | Warm business cache |
| --- | ---: | ---: |
| First visible invoice rows | 2,049.9 ms | 324.2 ms |
| Current synchronization complete | 2,049.9 ms | 367.3 ms |
| Encoded responses, including assets, authorization and headers | 1,245,692 bytes | 27,156 bytes |
| Invoice page / list API response | 200 / 200 | 304 / 304 |
| Final page's list cache hits | 0 of 1 | 1 of 1 |
| Automatic view-preference writes during opening | 0 | 0 |

The warm page and list validation requests took 16.66 and 24.49 ms. Live session checks now transmit allowed dataset identities against the code-owned metadata already in the verified page. Each context response decreased from 78,610 to 10,634 encoded bytes; total warm transfer decreased from the earlier same-fixture run's 163,110 to 27,156 bytes.

This real browser exercise found a no-op preference save that changed the authorization/presentation scope at every opening. The frontend now compares normalized effective settings, and the invoice-specific backend returns the existing version for identical settings. Actual settings changes and stale-version 409 protection were verified. The initial invalid measurement with zero hits was discarded as cache-performance evidence, not mislabeled as a cache win.

These are single-run local opening measurements, with normal browser asset reuse on the warm opening. The retained invoice fixture has no Alembic history, so the combined application's production readiness gate correctly rejected that fixture; no migration history was stamped to bypass it. The opening measurement used the actual Healthcare Flask component directly. Full fresh local, Life and cloud migration verification was performed separately. The default split register does not request the personal table-layout detail metadata, so its earlier first-detail delay remains outside this measurement and is not claimed fixed.

## Cache size, reuse and memory

The browser fixture retained 36,000 records in 900 bounded windows using approximately 5.77 MB of serialized cache data. The selected maximum was 50 MB, not reserved disk space. After garbage collection, browser JavaScript heap was approximately 1.57 → 1.62 MB; the business cache lives in IndexedDB rather than a growing in-memory record map.

Twenty unchanged window requests reused all 20 windows and transferred zero response-body bytes, versus approximately 107 KB for uncached fixture reads. That controlled warm phase had a 100% reuse rate. It is not a claim about production-wide hit rates. A mixed test sequence intentionally contained many cold requests, invalidations, evictions and authorization changes.

For tiny responses from the no-database fixture, validated IndexedDB reads could be slower than uncached local HTTP (approximately 79 versus 35 ms across twenty reads in one run). This is expected validation/storage overhead and is retained here to distinguish it from the real database savings above. No per-user business response cache is held in application workers. The API process retained roughly the same resident memory between cold/warm responses; cumulative process peak values are not interpreted as a cache-size allocation.

## Transaction safety and tracking overhead

Immediate per-table revision locks were rejected during implementation after an actual opposite-order transaction test reproduced PostgreSQL 40P01 while updating disjoint business rows. The final initially deferred flush locks affected sources in ascending order only at commit. Both competing transactions completed successfully in the corrected test.

For 36,000 individual UPDATE statements, no tracking took 1,928.20 ms, an earlier immediate counter took 2,794.88 ms, and the final deferred implementation took 2,277.07 ms. The final tracking cost was approximately 349 ms in total, or 9.69 microseconds per statement above no tracking. It was 18.5% faster than the earlier counter. PostgreSQL CPU was 1,880/2,750/2,220 ms respectively. Final commit processing took 4.46 ms. This is explicitly measured write overhead, not a claim that revision tracking is free.

A source stages at most 256 IDs per transaction; larger changes use one refresh marker. Up to 128 committed revisions per source are retained. Pending records disappear atomically at commit; failed transactions and savepoints do not publish revisions. Forcing the cache constraint IMMEDIATE from external maintenance remains accurate but forfeits deferred coalescing/lock ordering. The packaged application does not do so.

## Functional evidence

- 44 allocation/smart-filter database checks and 42 Chromium allocation checks passed. The allocation UI test used the real template/JavaScript with controlled API responses; database query checks used PostgreSQL.
- 105 invoice/remarks checks passed: 43 database behavior, 14 extended imports, 6 migration/backfill, 28 live Invoice UI/cache/cross-user, 10 live Excel preview/confirmation/retry and 4 view-preference no-op/change/conflict checks.
- 59 centralized cache browser checks, 12 native-navigation lifecycle checks and 8 compact-bootstrap checks passed, including workspace isolation, revoked access, quota/storage failure, selective invalidation, full-page/fragment identity and stale-request races.
- 31 deferred-clock concurrency, rollback, savepoint, journal-bound and user-label checks passed.
- 25 full-schema Healthcare cache checks and 20 final commit-notification, own-user presentation, sensitive-form and registration-contract checks passed.
- 30 independent Life checks passed through the actual password login, PKCE/one-use authorization code, signed SSO and signed permission synchronization. Life changes left all 181 Healthcare source clocks and the same-ID Healthcare record unchanged. Revoking the Life grant produced 403 on the next protected cache read/context while Healthcare access stayed authorized.
- The complete Healthcare cloud history applied all 200 migrations in a fresh isolated database, with no pending revisions, missing ORM columns or schema-contract problems. Fresh local Healthcare and Life histories were also verified independently. All historical migration file hashes from 0303 were preserved.

The delivered artifact excludes all test programs, screenshots, fixture workbooks, synthetic records, temporary scripts, logs, browser runtimes and PostgreSQL data directories.
