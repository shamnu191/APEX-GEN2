# APEX GEN2 0119 — Factory and Local Receiving Guide

> **Historical 0119 guide.** Build 0120 supersedes Sierra classification, confirmation caps and amendment issuance: canonical Supplier Name containing SIERRA determines local routing; Confirmed Qty may exceed Ordered Qty; Save Amendment immediately activates new lines on a placed PO without email. Follow [the current 0120 guide](../00_READ_FIRST_0120_SIERRA_RESTORATION.md) for these workflows.

Sierra local procurement uses the existing Purchase Order, PO lines, supplier responses and Warehouse Receiving records in the central PostgreSQL database. Factory confirmation records the supplier's response. Physical stock is recorded later by an authorized Warehouse user when goods arrive.

## 1. Admin setup

Complete both user permissions and supplier assignment before expecting a Factory user to see orders.

1. Open **Admin → Users → Staff Logins**. Open the existing active Staff login, choose **Enable Edit**, and locate **FACTORY → Order Request** in the permission matrix. Grant **View** to read assigned orders; grant **Edit** to save drafts and submit or revise responses. Edit includes View. Save through **Save Changes** using the existing account-edit requirements. A new account, if needed, uses **Create Staff Login** in this same screen.
2. Open **Master Data → Supplier Master** and select **View / Edit** on the actual Sierra supplier. In **Sierra Factory access**, select **Authorized Sierra Factory Supplier**. The supplier must be active.
3. Under **Assign existing Factory users**, search by username and select each intended user. Search results contain active Staff users with Factory View permission; refine the search if more than 20 match. Selected users appear as removable chips.
4. Enter **Reason for access change** and click **Save Factory Access**. This button saves the supplier designation and memberships separately from ordinary supplier contact edits. Confirm the saved message before closing.
5. In **Item Master**, verify each intended product's canonical **Manufacturer** contains `SIERRA` and its **Supplier** is the same supplier selected on the PO.

Factory permission alone does not give a non-Admin user access to every supplier. The user also needs an active assignment to the PO's supplier. Administrators retain their existing full-access privileges. Removing a user's assignment takes effect on the next protected request. Supplier designation cannot be removed while that supplier has unfinished local Factory POs; complete or cancel those orders through the authorized workflow first.

### Permission separation

| Work | Existing permission |
| --- | --- |
| View assigned Factory orders and exports | **FACTORY → Order Request: View** (`factory_order_requests`) |
| Save Factory drafts, submit responses and revise ETA | **FACTORY → Order Request: Edit** |
| View local receipt queue and receipt history | **WAREHOUSE → Warehouse Receipt: View** (`warehouse_receipt`) |
| Confirm actual local goods received | **WAREHOUSE → Warehouse Receipt: Edit** |
| Place previously received goods into locations later | **WAREHOUSE → Pending Allocation: Edit** (`pending_allocation`) |

Procurement creation, placement, amendments and financial access retain their existing permissions. Factory access grants no authority to change Ordered Qty, add PO items, receive Inventory, edit prices, or manage Item/Supplier masters. Warehouse access uses the existing Warehouse permissions; it does not require Factory supplier membership.

## 2. Which PO lines use the local workflow?

Local routing requires all of the following when an eligible PO line is created:

- Its Item Master **Manufacturer** contains `SIERRA`, case-insensitively, such as `SIERRA LIFE`.
- The PO's actual supplier is explicitly designated as an authorized Sierra Factory supplier.
- The Item's canonical supplier matches the PO supplier.

A product name containing “Sierra” does not establish eligibility. Mixed POs retain routing per line. Factory users see only the issued local lines belonging to their authorized supplier; unrelated lines and financial fields remain outside that view.

The designation applies to new eligible PO lines. Existing historical lines and Shipment/Dispatch records are not automatically reclassified or deleted. International lines continue through their established shipment and receiving workflow.

## 3. Place the PO before expecting it in Factory

Procurement may prepare and save a PO, then reopen its email/PDF workspace later. Opening **Send Email**, downloading the PDF or choosing **Email Created** prepares the correspondence; these actions do not issue a Factory request.

The request becomes visible after the authorized placement transition: successful **Send via ERP**, or **Mark Sent Externally** after the user actually sends the prepared email through the external system. ERP SMTP configuration is not required for the confirmed external-send route. A prepared external draft is distinct from a confirmed external send.

## 4. Factory responses

Open **Factory → Order Request**, find the PO and choose **View Order**. Lists and item tables show 10 rows per page. Search by PO, Item, NUPCO or PO Line; **Awaiting Response Only** helps find unanswered items.

1. Select the lines to answer. Editing a quantity, ETA or remark selects that line automatically.
2. Enter the **total Confirmed Qty** for each selected line and a real **ETA** for every positive confirmation. Enter line remarks if useful. Ordered Qty remains read-only; an **Active** quantity is shown when authorized cancellations reduced the current order.
3. Choose **Save Draft** to retain your selected entries without recording supplier confirmation. A draft belongs to the acting user and leaves canonical quantities, Shortfall, Waiting and Inventory unchanged.
4. Choose **Submit Response** when the selected answers are final. Other lines retain their existing answers or remain unanswered. Save or submit current-page work before changing page or filters.

Blank quantity leaves a line unanswered or preserves its existing response. **Zero is an actual response**, meaning unable to supply. A shortage is recorded only after a response exists:

| Active Ordered Qty | Submitted response | Confirmed Qty | Shortfall | Waiting | Line status |
| --- | --- | --- | --- | --- | --- |
| 1,500 | 1,000 | 1,000 | 500 | 0 | Shortfall |
| 800 | Blank | Awaiting Response | 0 | 800 | Waiting for Confirmation |
| 800 | 0 | 0 | 800 | 0 | Shortfall |

The overall confirmation status is **Partially Confirmed** while some active lines have responses and others remain unanswered. When all applicable lines have answered, shortages follow the existing Shortfall rules. Factory and Procurement read the same canonical response and ETA.

To revise a response, enter the new total quantity or ETA and complete **Response Remarks / Revision Reason**. Previous values remain in centralized history. Revisions cannot reduce quantities below existing physical commitments. If the order changed after the screen opened, reload and review the current values before submitting again; a saved stale draft is marked for review. Retrying the same submitted request does not duplicate confirmation.

## 5. Amendments appear after issue

Procurement uses **Amend PO → Review Amendment → Confirm Amendment** to add items to the same PO. Existing line identities, confirmations, ETA and receipt history remain intact.

A prepared amendment is not yet visible to Factory. After Procurement formally issues the amended version through the authorized sending/placement workflow, its eligible new lines appear under the **same Factory Order Request**, marked **New** and **Awaiting Response**. Factory receives the relevant amendment notification. Existing responses remain unchanged; the overall confirmation state may return to Partially Confirmed until the new active lines are answered.

## 6. Receive actual local goods

Open **Warehouse → Warehouse Receipt → Local Factory Orders**. Issued local lines become receivable after a positive submitted Factory confirmation. Use **Awaiting Receipt**, **Received** or **All Local Orders**, then open **Receive** or **View** for the PO.

1. Find and select the **Receiving Warehouse** and choose the actual **SFDA Status**.
2. For each batch received, enter **Batch**, valid **MFG/EXP**, **Good Qty**, and any **Damaged Qty** with its damage reason. Use **Add Batch** for additional lots of the same line.
3. Optionally expand **Allocate now**, select locations in that same receiving warehouse, and enter placement quantities. You may place all, some or none of the Good Qty immediately.
4. Review the entered quantities and choose **Confirm Receipt**. Check the committed receipt reference and **Receipt History**.

Good plus damaged quantities consume the remaining receivable balance. That balance is capped by the lower of the submitted confirmation and the current uncancelled Ordered Qty, less prior actual receipts. Unanswered, cancelled, unissued or unrelated international lines cannot be received through this local screen. Concurrent overreceiving is rejected without a partial stock save.

Good Qty enters the normal Inventory ledger at the receiving warehouse's protected **Unallocated** position, or the selected physical locations. Existing SFDA, hold, booking and stock-availability restrictions continue to apply. Damaged Qty creates the existing damage record and does not become usable Good stock.

## 7. Complete Pending Allocation later

Open **Warehouse → Pending Allocation** and search the original PO or receipt reference. Local receipts appear as **Local Purchase**. Choose **Place**, select valid physical locations in the receiving warehouse, and confirm the placement.

Partial placement leaves the remainder in the queue. Completed or used Unallocated stock leaves the queue automatically. Placement retains the same Inventory receipt and PO-line identity; it moves existing stock and its applicable reservations instead of receiving the goods again.

Local receiving requires no international dispatch, transit, port, customs, container or Bill of Lading entry. Existing international workflows remain available for the other PO lines. Email preparation, PO amendments and Factory confirmation do not themselves create physical Inventory movements.
