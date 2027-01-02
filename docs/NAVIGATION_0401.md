# APEX GEN2 0401 navigation results

All 72 measured submodule visits in 0401 showed only the intended destination from the first visible loader title through readiness. Each issued one destination document request, with no intervening Home request. In 0400 all 72 visits exposed an outgoing title and overlapping host and frame loaders. Neither build repeated an API path within a measured visit.

The tab host now keeps one animation active through essential work. The selected tab commits when the destination is ready. Each document carries one authorized catalogue, and the client reconstructs shortcut groups from it. Split panes and mobile registers process fewer unrelated DOM changes.

## Browser measurements

Each timing pair gives the median and nearest-rank p95 in milliseconds. Label time ends at the first frame containing the destination title, even if another title also appeared in 0400. Usable time ends at the first frame with the expected URL, the module ready and both loaders hidden. Network bytes and long tasks of at least 50 ms are totals per row.

| Visits per build | Build | Label p50 / p95 | Usable p50 / p95 | Encoded bytes | Long tasks |
|---|---|---|---|---:|---:|
| 36 first visits | 0400 | 37 / 449 | 509 / 934 | 15,990,737 | 21 |
| 36 first visits | 0401 | 20 / 104 | 456 / 848 | 14,640,069 | 17 |
| 36 repeats | 0400 | 25 / 266 | 418 / 842 | 7,468,669 | 13 |
| 36 repeats | 0401 | 20 / 83 | 404 / 748 | 6,142,491 | 11 |
| 12 loaded tab returns | 0400 | No loader | 40 / 61 | 0 | 1 |
| 12 loaded tab returns | 0401 | No loader | 36 / 65 | 0 | 2 |

### Usable time by destination

Each cell covers six visits. With this sample size p95 is the slowest observation.

| Workspace and destination | 0400 first | 0401 first | 0400 repeat | 0401 repeat |
|---|---|---|---|---|
| Healthcare Sales PO | 835 / 1052 | 758 / 848 | 552 / 636 | 599 / 832 |
| Healthcare Invoicing | 554 / 718 | 569 / 712 | 529 / 633 | 530 / 632 |
| Healthcare ASN Booking Request | 278 / 509 | 268 / 2162 | 306 / 399 | 266 / 293 |
| Life Sales PO | 392 / 452 | 320 / 443 | 277 / 313 | 269 / 316 |
| Life Invoice List | 793 / 890 | 611 / 757 | 574 / 1887 | 574 / 748 |
| Life Inventory Summary | 343 / 377 | 320 / 469 | 314 / 350 | 279 / 390 |

The largest outlier was a 2,162 ms first ASN visit. Repeat Healthcare Sales PO slowed at both percentiles. Healthcare Invoicing medians, Life Inventory Summary p95 and tab return p95 also rose. The traces do not establish the cause of these changes.

## Reproduction and limits

Run each build against equivalent isolated PostgreSQL 17 workspace pairs with a synthetic administrator and a threaded local Werkzeug server. Use headless Chromium 156 with two fresh contexts per workspace for each of desktop, iPhone 13 and Pixel 7 layouts. Disable the Navigation API for the iPhone layout. Each build had one interactive session at a time. The local runs shared host resources and used no artificial network throttling.

Start at Home. Open Sales PO, then Invoicing or Invoice List. Return to Home and open ASN Booking Request in Healthcare or Inventory Summary in Life, which lacks the coordinator entry. Repeat the sequence in the same context. Check browser Back and refresh, reopen Sales PO, add a Home tab and return with Alt+Q. First visits share the Home assets. Record animation frames from programmatic control activation, browser long tasks and DevTools network events. The mobile invoice step calls the application tab API.

After the timing run, the host was refined to withhold the title until a browser traversal exposes its destination. Both no-API layouts passed a repeat Back check. Separate isolated browser tests covered rapid replacement, direct links, Quick Jump, restored tabs, denied access, offline retry, Stay Here, draft cancellation and one POST per submission.

An isolated mobile DOM test measured ten repetitions after two warmups. Toggling 1,000 unrelated visibility attributes fell from 2.2 to 0.6 ms median. Inserting 250 two-cell rows fell from 4.25 to 1.5 ms and eliminated 500 descendant queries. Both versions kept a single list-return control on the visible selected pane.

These results cover local browser behavior. Physical devices, native Safari, installed apps, production latency and concurrent browser sessions remain unverified.

