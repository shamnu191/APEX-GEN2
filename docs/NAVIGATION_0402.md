# APEX GEN2 0402 navigation verification

Invoicing to Sales PO showed **Preparing Sales PO Data…** continuously on the corrected build. The launcher used one destination document request per selection in both workspaces. The reverse title was **Preparing Invoicing Data…** in Healthcare and **Preparing Invoice List Data…** in Life.

## Reproducing the regression

Use a fresh browser context, open Healthcare Invoicing and let the register become usable. Refresh the invoice frame and hold its list response for 720 ms. While that read is outstanding, activate the Operations launcher's Sales PO link programmatically. Delay the Sales PO document by 950 ms. These are test delays only. Keep the real register code and the browser Navigation API enabled. Record the click and both loaders, including the already visible Invoicing title before the new selection takes ownership.

The 0401 trace showed an overwrite of the **outer title**, followed by the outgoing frame writing its own Invoicing title. The previous document's list response called `paint` and `syncLocation` in `operations_invoicing.js`. Its `history.replaceState` aborted the Sales PO navigation signal while the browser continued requesting the Sales PO document. The abort handler cancelled the host ticket. With the prior frame still preparing, `paintCover` fell back to the committed invoice key. The next `pagehide` started a new visit. There was **one GET for /operations/** and no new Invoicing document request after the selection.

In 0402 the same-document replacement releases the stale signal and the accepted ticket keeps its authorized label. The frame stays covered until the incoming document confirms readiness. A second issue in 0401 exposed the last title synchronously before setting the new name on a hidden cover. This ordering occurred on all 36 ordinary launcher selections, including delayed visits. Frame sampling alone saw the correct destination in all 36. The corrected cover sets the new title before revealing it.

### One matched pair of live Healthcare traces

Times are milliseconds from invoking the Sales PO link. The prior committed key was `invoices::invoices.list_invoices` and the requested key was `operations::operations.order_tracking`. Both traces began during invoice visit 2.

| Event | 0401 | 0402 |
|---|---|---|
| Host accepts Sales PO at `depart` | Visit 3 at 16.3 | Visit 3 at 17.5 |
| `paintCover` calls `ApexDocumentCover.show` | Sales PO at 17.0 | Sales PO at 19.0 |
| Outgoing `showLoading` | Child writes Sales PO at 22.7 behind cover | Child stays hidden |
| `syncLocation` causes abort | 621.1, visit 3 cancelled at 621.2 | 518.1, same-document replacement at 518.4, visit 3 retained |
| Title after late response | Outer Invoicing at 621.8, child Invoicing at 628.0, outer hidden at 651.9 | Sales PO remains visible |
| `pagehide` | Visit 4 at 1117.9, previous Invoicing text exposed at 1118.9, blank at 1119.1 | Visit 3 at 1436.1, Sales PO |
| `arriving` | 1166.9, Sales PO restored at 1167.6 | 1523.3, Sales PO |
| `attach` and `actualPage` | 1265.0 and 1265.2, Sales PO | 1562.2 and 1562.4, Sales PO |
| `presenting` commits Sales PO | Visit 4 at 1601.8, cover hidden at 1603.4 | Visit 3 at 2091.1, cover hidden at 2092.9 |
| First usable frame | 1609.5 | 2101.1 |

The delayed refresh test failed on 0401 and passed on 0402 in two desktop contexts and one Pixel 7 layout. The single paired 0402 run above was slower. A separate browser test with controlled essential work in both workspace shells also caught the 0401 reversal at frame boundaries. The full application's transient Invoicing rewrite in the table occurred between frame samples.

A second live test used pointer clicks in an already usable register. A search response was delayed 1.85 seconds and the Sales PO document 2.3 seconds. In 0401 the loader disappeared at 1112.3 ms and restarted with an empty title before Sales PO returned. In 0402 visit 4 retained Sales PO from 98.1 ms through the late `syncLocation` at 1200.8 ms until the cover closed at 3037.4 ms. First usable content took 3427.1 ms in 0401 and 3045.4 ms in 0402.

## Coverage and measurements

Each build ran 19 steps in each of six fresh Chromium contexts. Both workspaces used desktop, Pixel 7 and iPhone 13 layouts. The iPhone layout disabled the Navigation API to exercise fallback handling. The tests used an isolated PostgreSQL pair, test accounts and a local threaded server. The harness supplied two permitted shortcut keys in the personal shortcut response without saving preferences. Quick Jump looked up an existing test PO in Healthcare and a production line in Life.

The 114 checks in 0402 passed. For the first two contexts the saved-tab restoration step was repeated after the final Home template change and its final result used. The matrix included initial Invoicing, three launcher round trips, two shortcut clicks, Quick Jump, browser Back, Home, a Home card, a return to Invoicing, rapid replacement, a final Sales PO, a new tab, a return to the loaded Sales PO tab and a saved-tab restoration.

- The six rapid tests requested Sales PO then ASN Booking Request in Healthcare or Inventory Summary in Life after 95 ms with a 400 ms document delay. Each accepted target appeared once in order. The second destination became usable in every case.
- All six loaded-tab returns in each build used zero document or fetch requests and showed no loader. Saved-tab restoration requested the authenticated Home shell and the saved Sales PO document. Home did not appear as the restored title in the final templates.
- Back used nine document requests in each build. The three Healthcare traversals each loaded the prior register URL and its cleaned URL through the existing retired-visit handling. Life used one document per Back. Older-browser traversal and saved-tab startup can begin without a known destination name. Neither case lost a name after the destination appeared in 0402.
- Separate 0402 desktop checks in both workspaces used Stay Here during a delayed GET. The same document and an unsaved test text field survived. Offline selection showed a failure. A manual retry after reconnecting made one Sales PO GET and reached the intended view.

### Time to usable content

Times are median and nearest-rank p95 in milliseconds. Usable means the first animation frame with the correct active path, module readiness and both loaders absent. Each launcher round trip includes both directions. First-round figures start with fresh browser contexts already displaying Invoicing. The slow round delayed each destination document by 420 ms.

| Scenario | Steps per build | 0401 median / p95 | 0402 median / p95 | Documents per build |
|---|---:|---:|---:|---:|
| First launcher round | 12 | 924 / 1266 | 815 / 1466 | 12 |
| Warm launcher round | 12 | 825 / 1351 | 675 / 1121 | 12 |
| Delayed launcher round | 12 | 1207 / 1608 | 1091 / 1559 | 12 |
| All launcher rounds | 36 | 961 / 1566 | 872 / 1466 | 36 |
| Loaded-tab returns | 6 | 56 / 186 | 54 / 79 | 0 |
| Browser Back | 6 | 1101 / 1588 | 902 / 1565 | 9 |
| Entire matrix | 114 | 804 / 1608 | 756 / 1565 | 123 |

Across 36 launcher visits the median first frame with the requested name moved from 82.7 to 59.1 ms. First-round usable p95 increased. Sales PO usable medians including delayed visits increased from 1022 to 1042 ms in Healthcare and from 727 to 762 ms in Life. Invoicing medians fell from 965 to 802 ms in Healthcare and from 957 to 876 ms in Life. Samples are small and share test machine resources.

Across the full matrix, network instrumentation counted 123 document requests per build and 106 versus 107 fetch or XHR starts. The latter difference included two more notification count reads and one fewer static asset fetch in 0402. Encoded bytes recorded in the measurement windows rose from 39,036,082 to 39,071,297. Top-window long tasks fell from 115 to 93 and their combined duration from 10,850 to 7,968 ms.

## Regression criteria and limits

Record both loader titles at visibility and text writes, relevant DOM mutations and each animation frame. Record the host ticket, pending and committed keys at navigation callbacks. Track document requests separately. The test harness added read-only probes to the served host script and the browser contexts. Synchronous DOM observations can include states too brief to reach the display. A child with layout underneath the opaque cover is recorded separately. These probes add overhead.

Collapse adjacent equal titles. For an ordinary Invoicing to Sales PO click, require exactly one title, **Preparing Sales PO Data…**, and one destination GET. For the in-flight refresh test, capture the prior state and assert the same rule from the first Sales PO title write through readiness. Reject any subsequent Invoicing, Home, generic title, blank, gap, duplicate visible loader or replacement ticket. Also verify the final active path and tab identity. Reverse the test with the workspace-specific invoice label. For rapid switching allow the next accepted name and reject any return to a superseded name.

These are local browser tests. Device layouts used Chromium emulation. Physical phones, native Safari, installed app caches, production network conditions and every possible submodule pair were outside this test matrix.
