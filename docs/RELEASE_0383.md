# APEX GEN2 0383 · Sales and inventory on mobile

The starting distribution was APEX_0382_DigitalOcean_CMDOR.zip. This release changes the compact phone and tablet presentations of Sales PO, Invoices, Inventory and Inventory Summary. It uses the existing signed-in workspace, module chooser, tabs, display preferences and theme.

## Using the screens

- Open an order or invoice from the register. Tap its reference to choose another record. Tap the amount to see its breakdown. The VAT heading switches the displayed unit and extended prices. The footer covers the full matching selection. The header always describes the authorized document.
- Submit a search with the keyboard. Use Go to line for a printed PO line number and the range at the foot of the table to choose a page. Previous and Next move across page boundaries. Linked invoices, related orders, PO lines, stock, receipts and positions use permanent keys.
- Open Line details & actions or the invoice status panel for the original authorized forms. These forms retain their save, approval, attachment and validation rules. Where an older Life invoice has only an inclusive snapshot, the net price and VAT require a matching linked line price. A dash denotes unavailable information. Life factory orders retain their existing workflow.
- Find item opens the stock register. Use Filter for warehouse scope, advanced filters and register controls. The batch opens receipt details. A tap on a location expands its position. Inventory Summary groups by item and uses the same stock detail. Existing filtered exports remain available. Sales demand is separate from physical holds. Life stock is already net of production assignments and quantities are grouped by unit.
- Back restores the in-tab selection and scroll. A short-lived, workspace-, user- and tab-specific reload bookmark contains navigation parameters only. Reopening a record fetches current authorized data. The views have no posting endpoints or timers.

## Deployment

1. Keep the live Stage 2 App Spec, existing encrypted bindings, service sizing, account and database settings, domain, signing keys, worker settings and deployment triggers. The packaged configuration is in `deploy/app.yaml`. No App Spec upload or database backfill is required for a configured 0382 deployment.
2. Deploy normally from the existing repository. Keep the paired PRE_DEPLOY gate and read-only web startup. The Healthcare revision remains `20261227_0382_adjust_zero` and Life remains `life_0055_adjust_zero`. Do not change schema stamps. Both databases keep their independent identities, sessions, transactions and histories.
3. Check the PRE_DEPLOY result, liveness at `/healthz` and readiness at `/readyz`. Keep the previous service until the candidate passes readiness. Check an existing session in both workspaces, open a permitted order and a split receipt, then allow normal drain. Revert the application commit to 0382 if needed. No database downgrade is required for this change.

## Validation on disposable data

- Compared the supplied interactive references with Chromium runs of the application at 320, 360, 390, 430 and 820 CSS pixels in both themes. Checked the four mobile screens in each workspace, the original navigation, forced Mobile and return to Desktop. The actual APEX header retains its workspace controls and business dates use DD-MM-YYYY.
- A 400-line PO matched the desktop counts of 240,000 ordered, 520 invoiced and 239,480 remaining. Its SAR 12,900,000 total included 900,000 VAT. A filtered 18-line selection retained the original PO total. Tested the price switch, page 3, crossing pages, line 0400, linked invoice selection, line editor, delivery request entry and Back.
- A 12-line invoice showed 480 units and SAR 27,600 including VAT. Searching the second batch returned one 40-unit line with two 20-unit deliveries and the correct receipt links. Tested a direct invoice with no PO and an invoice linked to two POs. A restricted salesperson saw 200 authorized PO lines with no price fields. A partially visible invoice was denied. A permitted Direct Customer invoice omitted restricted financial values.
- Two independent receipts with the same batch text stayed separate. One had positions of 80 and 50 PCS. Filtered summary workbooks matched 510 PCS in Healthcare and 550.125 kg in Life. Checked warehouse drill-down and Back. The inventory-only account received no Sales PO metrics. Posted an approved decrease to zero and a subsequent approved increase on disposable positions in both workspaces.
- The selected line survived browser refresh. A round trip between two loaded tabs preserved the line and unsent search and recorded zero browser requests during switching. Desktop content comparisons against 0382 matched in nine views, including Stock Adjustment, Delivery Requests and Life factory orders.
- The DigitalOcean App Spec passed the local doctl schema check. Checks used local PostgreSQL databases and emulated Chromium devices. Physical iOS and Android hardware, a production dataset, live DigitalOcean cutover and external OneDrive transfers were outside these checks.
