# APEX GEN2 0384 · Mobile invoices and Sales PO lines

This release continues from APEX_0383_DigitalOcean_CMDOR.zip. Use the existing DigitalOcean App Spec and deployment process. Both migration histories are unchanged. Existing invoice and order routes retain their authentication, workspace restrictions, audit history, validations and transaction handling.

## What changed

- Phone and tablet invoice cards show the invoice number, date, receipt status, facility, line count, quantity and authorized totals. In Healthcare, tap Invoices to choose the register. Use Filters for additional criteria. Search runs on Enter. Desktop Full View preferences remain separate from the compact layout.
- Open GR & payment to see receipt and payment details for the selected invoice. The page uses that invoice's existing authorized response. Its Back control restores the invoice and the preceding card list keeps its search. Direct customer invoices have POD & payment.
- Expand Invoice details for the original permission-controlled invoice actions. Open Remarks & activity to read the available history. Healthcare retrieves those records on demand. The linked PO control opens the corresponding order.
- The Sales PO line presents Request delivery without an adjacent Inventory button. The line table scrolls inside the visible area between the record heading and bottom navigation. Page controls and Go to line still work.
- The compact viewer uses the available height within both the current tab and the outer app window. It recalculates the scroll area on rotation, keyboard resizing, tab restoration and page resumption.

## Release checks

The application was exercised in WebKit and Chromium against a disposable Healthcare database. The checks covered invoice selection, receipt navigation, going back, direct invoice links, the authorized form, register preferences, linked orders, portrait and landscape sizes, a 12-line invoice and a 400-line Sales PO. The Sierra Life card template was checked separately with sample data and values hidden and visible.

Browser emulation does not verify physical iPhone behavior. For device acceptance, save any work and reopen APEX after deployment. Compare Safari and the Home Screen app with the same account. Check the invoice list, receipt screen, return path, scrolling from inside an item row and the final Sales PO line in both orientations. Check the existing desktop Full View separately.

## Rollout

The application generates new versioned asset URLs for the changed files. Existing open sessions can continue using the previous scripts until the page is reopened. No site-data reset is needed. Use the existing readiness and migration gates. The prior 0383 release remains schema compatible for rollback.
