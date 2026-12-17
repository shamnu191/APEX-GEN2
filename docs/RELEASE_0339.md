# APEX GEN2 0339 · Navigation loading and browser icon

17 December 2026 · Sierra Healthcare and Sierra Life

## Scope

0339 continues the complete APEX_0338_DigitalOcean.zip release. The working copies of the 0338 DigitalOcean and complete application packages matched. This update changes presentation, readiness signals and release identification. Both database heads, migration manifests, BIGINT identities, permissions, signed intercompany messages, five-minute recovery, transactional validation and business operations are unchanged. No new configuration or data repair is required for a fully deployed 0338 release.

## What caused the gaps

The outer document sent its first page as inert data. Until the host script arrived it had neither a visible loading surface nor a browser icon. Inside the module, a blocking tab script ran ahead of the indicator. Tab attachment could expose a destination while register preparation still hid its content. Scripted replacements could bypass click handling. Access changes could hide all frames while a new authorization check was still pending. The invoice register also has a separate initial data read.

The outer document now renders the existing animation and its critical styles ahead of the tab script. It passes the original response to the first frame once. A destination can take over with a styled indicator, ready content, valid empty state or actionable error. The current visit owns the handoff. The first usable view waits for required scripts, register layout and essential reads. There is no minimum animation duration.

Foreground lists, previews, filters, editors and lookup results use smaller instances in their own area. Existing login and workspace transitions retain their own controls. Returning to a live tab retains the same document. The launcher, Home design, tab controls, shortcuts, saved preferences and Alt + Q remain in place. Recovery does not automatically replay form submissions.

The outer browser document and standalone pages use the existing branded SVG and 192-pixel PNG. Both are served through the correct workspace's content-versioned static path. Module icons and browser titles retain their existing source.

## Local verification

Tests used headless Chromium 156 with the full application and two isolated PostgreSQL databases containing synthetic records. Screenshots captured the foreground viewport. Sampling inspected the visible frame and loading artwork during injected delays. Some checks deliberately returned errors or interrupted a connection.

| Check | Observed result |
| --- | --- |
| Home, main module, submodule, detail and back | Healthcare Operations, Sales Orders and selected record preview passed. Life module selector, Master Data, Finished Products, editor, filters and Back passed. Factory tracking and a valid empty view also opened. |
| Other ways to open a page | Direct single-module entry, a pinned module, Quick Modules to ASN Booking, a notification link to a selected invoice, Stock Adjustment deep links, manual tab reloads, browser refresh and a scripted replacement opened the expected screens. Both workspace switch directions passed. |
| Separate delays in each workspace | Tested a 1.6 s document wait, 1.7 s host script wait, and separate 1.8 s waits on the tab controller, Aurora CSS and register script. The viewport showed the original graphic during the waits. No blank interval was observed in the sampled frames. |
| Data readiness | A 2.3 s delay on the Healthcare invoice list kept the indicator visible through the real initial read. A controlled delayed readiness task in Life verified completion and timeout handling. A 3 s delay on notification code allowed Home to become usable first. |
| Local reads and downloads | Delayed Sales Orders results, record preview, Life master filter and editor showed regional progress. The shared location picker showed the local animation and a valid empty result in both workspaces with a controlled lookup response. The rest of the page stayed available. The Life Excel download completed. Reduced motion disabled the moving packet animation. |
| Cache and tab behavior | The measured first opens and manual reloads requested one destination document apiece. Repeated cached visits reused both tab scripts with zero transferred bytes. Hidden Alt + Q and visible tab switches issued zero document, fetch or XHR requests in the test windows. A test draft survived. Browser Back and Forward reused loaded tabs. |
| Concurrency and cancellation | Two overlapping requests completed out of order without the earlier one taking focus. Stay Here retained the original screen. A slow access redirect and browser refresh displayed the graphic during the wait. |
| Error recovery | Simulated HTTP 401 and 403 responses on the initial invoice read offered Sign in and Return to Home respectively. A failed document offered Back to workspace. A connection reset and independent failures of the host, tabs and loader scripts recovered on explicit retry. |
| Browser icon | Login, workspace selection, both Home pages, deep links and modules declared both icons in the top document. Chromium decoded both images and rendered branded pixels. Direct image requests returned HTTP 200 with the correct media types and immutable caching without a sign-in redirect. |
| Distribution | All 91 changed JavaScript files passed syntax checks. The original SVG artwork and animation keyframes matched 0338. The package gate requires the icon pair, loading assets and templates in both workspaces, the Life UOM catalogue, migration manifests and maintained App Spec. |

## Verification limits and rollout

The desktop Chrome and Edge executables could not start in this environment because the operating environment denied their local browser socket. The native desktop tab strips still need visual confirmation in both browsers. The Chromium checks verified the document and image responses. Screenshots and sampling cover the paths listed above and cannot establish every frame on every device or every role-specific form. These checks used local data and controlled delays. No live DigitalOcean deployment, production account, desktop browser profile or production database was used.

Follow [DigitalOcean deployment](../DIGITALOCEAN_DEPLOY.md). The reviewed App Spec policy and merge process are unchanged. Deploy the complete 0339 release through the existing gates. Check the readiness header, save any open work and refresh once to pick up the new document. No manual cache clearing is needed. Review the tab icon in Chrome and Edge at login and after switching workspaces. Verify a fresh module, a slow register, a previously open tab and a download. The fully deployed 0338 release can use the same schemas for rollback.

