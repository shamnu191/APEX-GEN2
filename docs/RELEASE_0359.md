# APEX GEN2 0359 · Tasks quick tabs

21 December 2026 · Sierra Healthcare and Sierra Life · Based on 0358 DigitalOcean

## Layout

The quick tabs now start at the left edge of the search field. Unresolved, Overdue and All use their natural widths. The remaining space follows All, keeping the sort control on the right. The usual gap is 12 px between tabs and 4 px between a label and its count. At narrow widths, the gaps shrink when needed to keep larger counts beside the labels.

The previous narrow-panel rule distributed unused width between the buttons. At a panel width of 360 px with zero counts, Chromium measured 53.5 px between buttons in 0358 and 12 px in 0359. The previous large-count rule also stacked badges under their labels. Both corrections are confined to the two Tasks stylesheets. The existing palette, type, active underline, default selection, counts and application behavior are retained.

## Verification

- Chromium rendered the shipped Tasks templates, scripts and styles with controlled task responses. Both workspaces passed at panel widths of 320, 360, 380 and 420 px in light and dark themes. Checks covered zero, two-digit, three-digit, four-digit and five-digit counts.
- Layout checks measured the left and right edges, tab and badge spacing, inline counts, active underline and clearance from the sort control. The desktop sequence tested initial Unresolved, Overdue, All and the return to Unresolved. A second run used the narrow viewport layout. These runs covered 320 desktop and 80 narrow viewport states.
- Each tested tab change issued one list request without applying draft search text. Sorting by oldest still sent the expected sort key.
- The read-only paired gate passed on a local PostgreSQL pair at Healthcare cloud head `20261220_0354_qty` and Life head `life_0052_direct`. Both local health endpoints returned HTTP 200. Readiness identified build 0359. The tested 0358 asset URLs redirected to valid current files for both workspaces.

## Deployment

Keep the existing Stage 2 App Spec, bindings, PRE_DEPLOY job and standard GitHub deployment. No new migration, data change, role change or new environment variable is required. The same schemas support restoring 0358. Verification used local test data and Chromium. No production deployment or live user session was used.
