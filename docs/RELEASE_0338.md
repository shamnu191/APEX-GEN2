# APEX GEN2 0338 · Module loading animation

17 December 2026 · Sierra Healthcare and Sierra Life

## What changed

0338 continues the complete 0337 release. It restores the original database-to-table graphic and the “Preparing … Data” message as a module opens in a new workspace tab or reloads through its tab control. The indicator follows the document request and hands off to the module's existing loading and error handling. It adds no minimum wait, polling or data requests.

The 0334 tab handler took over module links before the earlier navigation animation ran. The host displayed the destination frame while it was still blank. The repair keeps the current header and tab row available above the original animation until the new document is ready to take over. Stay Here can return to the source page. A late response cannot bring an inactive module to the front.

The Home design, header, tab preferences, Alt+Q behavior, database schemas, workflows, permissions, notifications, five-minute intercompany recovery and MDOR service settings are unchanged. The asset version updates automatically. After deployment, save any open edits and refresh the browser once to load the new tab host. No cache clearing or sign-in reset is needed.

## Local verification

The baseline reproduced a blank module area during a delayed Sales Orders request. With 0338, authenticated Chromium sessions against a local pair of PostgreSQL databases verified the following behavior.

- Opening Sales Orders and Stock Adjustment from Home showed the named animation, made one document request each and cleared the indicator on arrival.
- The centered Modules selector opened the Life Factory section with the original indicator. Invoicing showed it on first open and manual reload. The visible tab row stayed accessible.
- Switching between loaded tabs by click and Alt+Q in each workspace generated zero additional document, fetch or XHR requests during those switches.
- Stay Here restored the prior page. A delayed ASN Booking completed in the background after switching away. Overlapping Production and Finished Products opens kept the correct foreground indicator.
- A simulated HTTP 500 allowed a return to the workspace. Reduced motion kept the loading message visible with the moving dots disabled. No browser script errors were observed.

These checks used local test records and deliberately delayed responses. No production data or live DigitalOcean deployment was used. See [deployment instructions](../DIGITALOCEAN_DEPLOY.md) and [the underlying 0337 release record](RELEASE_0337.md).
