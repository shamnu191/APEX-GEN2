# APEX GEN2 0314 — Factory layout and workflow corrections

Date: 13 December 2026. Baseline: the complete0313 Production/Quarantine build, originally based on0312.

## Production and Quarantine layout

The desktop workspace now occupies the available ERP container height. Its left queue stays in place while the right detail panel scrolls independently. Long queues retain their own bounded list scroll and pagination so every record remains accessible. The right detail heading stays visible while reading its contents.

The left cards use readable stacked content and a wider desktop column, restoring the approved reference structure instead of inheriting compressed generic card styles. Production and Quarantine have Full View / Exit Full View controls. Full View hides the queue and surrounding local headings while expanding the same detail panel. Escape returns to the split view when no action dialog is open. Selection, entered actions and current scroll position are retained. Narrow screens retain the responsive stacked layout.

The native Factory submodules now share the Healthcare-style page-control rail: Back to Modules, filters, Card Customization on card queues, and Hide / Show Top Details. Hiding headings does not hide the only Create, Add or Save action. Production and Quarantine support reference visibility, field selection, field ordering and individual widths. Settings use the existing user-owned Sierra Life profile, separately per screen; no business state is stored in these preferences.

## Cancel Production and return to Sales PO

Cancel Production is visible at the bottom of an editable Pending or Running production order.

For a pending order, enter a reason and confirm cancellation. The reservation is released, the unfinished approved schedule quantity becomes available to add again, and the application opens the associated Sales PO.

For a running order, record any actual output first. Cancellation asks for a reason and the additional consumed, returned and waste quantities for every issued raw-material lot. The three values must account for that lot's entire unreconciled balance, using an approved unit conversion. Returned stock is posted to its eligible original lot. The run and any linked slot are closed, and only the unfinished commitment returns to Sales PO.

Previously recorded output batches, production waste, Quality releases, Quality rejections and stock movements are retained. Cancelled partial orders continue to contribute their retained output to schedule commitments; QA rejection is deducted through the same shared calculation. The customer progress projection uses that calculation as well. Completed production cannot be erased with the cancellation action. Stale revisions, invalid quantities, unapproved conversions and ineligible return lots are rejected. Retrying an already successful cancellation does not create another movement.

## Quality release and Pending Allocation

Production completion still goes directly to protected Quarantine without a location field. Clearing Quality still requires no file upload; historical files remain readable, and hold/check/verification permissions continue to apply.

Release to Inventory now moves the approved quantity to **Inventory → Pending Allocation**, without asking for a warehouse or location. This replaces the destination-selection behavior introduced in0313.

One finished-goods receipt remains the stock owner. The new Factory Quality Release queue line references that receipt and batch; it does not receive the goods a second time. The warehouse chooses physical locations during Pending Allocation. A batch can be partially placed or split across several locations. A later Quality release reopens the same queue line for the newly released units. Placement uses a replay token and request digest to avoid duplicate movements.

Existing0313 physical placements remain intact. Older one-position batches adopt the new route only when an explicit subsequent release is made. Their previous released, staged and dispatched quantities are preserved. No bulk stock relocation occurs during migration.

Stock awaiting placement cannot be staged or dispatched. Shipping uses physically placed quantities, subtracts quantities already staged, and issues from the actual locations. Quarantine and Production details continue to show authoritative linked batch totals; Quarantine also shows the remaining Pending Allocation quantity and a link when the user has access.

Pending Allocation uses its dedicated View/Edit permissions without requiring a second general Inventory grant. Existing production-line and customer restrictions still apply to factory batches. Shipping summaries cap shared physical availability once per batch so multiple PO lines cannot inflate the displayed total.

## Review PO Request

The Operations entry formerly labelled Order Requests is now **Review PO Request**. Its normal queue includes both current FactoryFlow requests and eligible earlier Healthcare requests. Existing replies, proposals and dispatch history retain their established review actions.

An unanswered, properly mapped earlier request can enter the current workflow through the ordinary Review action. This is a protected POST with fresh authorization and eligibility checks; viewing a request does not convert it or write to another workspace database. Repeated Review requests are handled idempotently. Signed incoming revisions can also route eligible unanswered requests through the existing local intake service. A manual initialization command is not required for these requests.

Line and customer restrictions continue to apply. Setup warnings remain visible to the configured product team while manufacturing stays blocked until the underlying setup is resolved.

## Healthcare invoice Excel

Both the main Invoices sheet and the detailed Invoice Lines sheet begin with PO Number, PO Line and Invoice Number. A main invoice row can show its several PO-line references without duplicating invoice-level financial totals. The detail sheet retains individual item/PO-line quantities, invoice date and financial data. Leading-zero line references and large technical identifiers remain text where appropriate. Exports cover the full filtered data set, independently of the page currently displayed.

## Upgrade and verification

The additive Sierra Life migration is `life_0027_factory_pending`, following `life_0026_quarantine_ui`. It adds FACTORY to the existing inbound queue's allowed sources and prevents factory queue headers from claiming external purchase or shipment roots. It does not move stock or reset historical records. Healthcare remains at `20261213_0311_workflow`; its migration history is unchanged.

Use the normal application updater or PRE_DEPLOY migration gate before starting this version. Keep the existing two-database configuration, uploaded documents and signing keys. No new Python dependency or external service is introduced.

Verification includes application construction and mapper configuration, affected template/JavaScript checks, actual handler and service-body checks for the new actions, generated Excel workbook inspection across multiple export fetch windows, and PostgreSQL16 single-user execution of the new migration and stock/commitment queries. The checks cover partial release, partial placement, split locations, staged/dispatched balances, repeated requests, cancellation with retained output, exact material conversions, scope restrictions and full report export.

The provided package contains the application and release documentation. Temporary verification scripts, fixtures, Python environments and database files are excluded. An authenticated browser connected to restored application databases was not available in this environment; full deployed end-to-end and pixel-rendering verification are not claimed.
