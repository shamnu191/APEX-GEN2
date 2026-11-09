# Supplier confirmation and additional quantities — build 0120

> **Historical0120 guide.** Follow [the current0121 guide](../00_READ_FIRST_0121_INTERNAL_FACTORY.md) for internal Sierra PDF/review, Confirmed Orders, local Dispatch and receiving authority. Its current instructions supersede the0120 Sierra email and new-order direct-receiving flow below.

Supplier and Factory confirmations may exceed the current ordered quantity. Recording a larger confirmation does **not** increase the original Purchase Order quantity or physical Inventory.

## Example

For an order of 1,000 PCS and a supplier response of 1,200 PCS, the application records:

| Value | Quantity |
|---|---:|
| Ordered Qty | 1,000 |
| Confirmed Qty | 1,200 |
| Additional Confirmed Qty | 200 |
| Shortfall Qty | 0 |
| Waiting for Confirmation | 0 |

The line displays **Confirmed — Above Ordered Qty**. Additional confirmation is a supplier response; it is not a PO amendment or a Warehouse Receipt.

## Factory → Order Request

The list shows the canonical Supplier Name and supports searching by Supplier, PO, or Item. The existing supplier access permissions still determine which orders a Factory user can open.

Open the order, select the required lines, enter Confirmed Qty and a real ETA for each positive response, then choose **Save Draft** or **Submit Response**. A quantity above Ordered Qty produces a compact warning showing the additional quantity. The warning does not prevent an authorized submission.

**Save Draft** retains the entries privately without submitting a Supplier Response. **Submit Response** records the selected lines through the existing canonical Supplier Confirmation service. A blank quantity leaves that line unanswered; an explicit zero records an unable-to-supply response. Positive responses require an ETA. Enter a reason when revising a previously submitted quantity or ETA.

Factory users cannot change Ordered Qty or receive Inventory through this form. Quantities and ETAs remain associated with the same canonical PO Line and Supplier Response records.

## Procurement Supplier Response

Authorized Procurement users can record above-ordered quantities through the existing Pending Orders response form, the response form opened from Open Orders, and the existing corrected-total workflow.

For a local Sierra order, enter the real ETA in the applicable line. International supplier responses retain the existing ETD requirement. An international ETD is not substituted for a local Factory ETA.

The same additional-quantity warning appears in the form. Blank values leave unanswered lines waiting. After saving, the PO View, Open Orders, Factory view, and exports show the actual submitted quantity.

In **Update PO & Supplier Confirmed Qty**, leave Revised PO Qty at its current value when only the supplier confirmation needs correction. The original quantity changes only if an authorized Procurement user explicitly edits that field. There is no requirement to increase Ordered Qty merely to accept additional supplier production.

## Status, reporting, and receiving

Shortfall is `MAX(current uncancelled Ordered Qty − Supplier Responded Qty, 0)`. Additional Confirmed Qty is `MAX(Supplier Responded Qty − current uncancelled Ordered Qty, 0)`.

An unanswered active line has Waiting for Confirmation and no Shortfall. A response below Ordered Qty has Shortfall and no Waiting. A response equal to or above Ordered Qty is confirmed. If other active lines remain unanswered, the overall PO remains Partially Confirmed.

Factory Excel and the Purchase Orders report include Additional Confirmed Qty, actual confirmation, Shortfall, and Waiting. Item Analysis retains the actual Supplier Confirmed Qty and offers an Additional Confirmed Qty column. Its dispatch calculations and the current procurement forecast retain a separate quantity bounded by the uncancelled PO authority.

A fully answered local order remains in Open Orders while actual goods are still awaiting receipt. Warehouse Receiving keeps its existing permissions and quantity safeguards. In the 1,000/1,200 example, the additional confirmation does not by itself authorize a 1,200-unit receipt. Existing local receipt capacity remains bounded by the 1,000-unit uncancelled PO, less already received goods. Historical and direct local receipts are reconciled through canonical PO-line relationships without adding the same receipt twice.

Negative, fractional, invalid, or unsupported-size quantities remain invalid. Response corrections cannot fall below evidenced dispatch or physical receipt commitments. Existing permission checks, stale-form checks, transaction rollback, and confirmation retry protection remain in effect.
