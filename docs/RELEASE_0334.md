# APEX GEN2 0334 release and validation

## Using workspace tabs

Use the gear to choose saved modules and adjust pin order, layout and density. Temporary tabs appear beside pins. Select a label to open or resume its page. Alt + Q cycles through loaded modules. Clicking the close button ends that visit. Fresh module entries clear temporary searches, selection and paging. An explicit drill-down can supply new criteria.

Pins and layout save to the user's workspace preferences. Show and Hide stay local to the browser. A restored label loads its module only on selection. An explicit browser reload loads the addressed page once. Sessions keep working forms in their live views. Save drafts before a full reload, sign-out or workspace change.

The bell shows unread messages. Action Required keeps its separate pending-work count. Reading a notification leaves the related business obligation open. New purchase orders requiring individual acknowledgement keep that rule.

Healthcare Warehouse can choose Direct or ASN on PO delivery requests. Booking and optional allocation share the reply transaction. A booking without allocation remains available for later allocation.

Sierra Life revision `life_0048_qa_0334` restores unambiguous stock links and posts only untouched completions supported by production evidence. Ambiguous histories remain available for review. Existing QA approvals, releases and warehouse stock are preserved.

## Observed results on isolated PostgreSQL 17 databases and Chromium

| Area | Result |
| --- | --- |
| Navigation | Inventory to Invoices and back kept the search in both workspaces. Closing and reopening Inventory cleared it. A populated queue kept its selected record, preview and 168-pixel scroll position. Dismissing the close prompt preserved both unsaved ASN fields. |
| Tabs | Click and Alt + Q switching, including while hidden, produced zero HTTP requests and zero SQL during measured switching windows. Analytics switching was also checked. Restoring 60 labels on Home fetched no idle modules. A different account received its own layout and retired the previous account's live frames. |
| Presentation | Header control geometry matched the existing header at 1520, 850 and 390 pixels in both workspaces. Show and Hide kept their coordinates. Panel expansion sent no preference POSTs. |
| Notifications | Three unread became two. A duplicate read retained two. Bulk acknowledgement hid the zero badge and reload retained zero in both workspaces. A failed read retained three and allowed retry. |
| Excel | 54 workbook responses and four expected validation rejections were checked. Page 2 of a 23-match search at 10 per page exported 23 records. A zero-match search exported no data rows. Unsubmitted Inventory edits did not change the download. Several smoke cases used empty results. |
| Dates and facilities | Checks covered the requested date window, two different line schedules, mixed-area invoices, matching and mismatched facility totals and a restricted actor. Facility Name applies to Healthcare Invoices and Sales Orders. The legacy Life Operations model has no equivalent field. |
| PO delivery replies | Both screens reflected the linked ASN. Tests covered Direct, ASN with and without allocation, later allocation, Back to Direct, invalid dates, permission checks, rollback, concurrent submissions and replay. |
| Quarantine | Production replay created one 22-unit output. Approval kept the batch in quarantine until release to Pending Allocation. A partly processed historical lot retained its balances. Repeated recovery added no further stock or audit rows. Tests covered administrators, line viewers, line editors and denied access. |
| Receipts | Life and international shipments were tested with 0, 8 or 22 units placed immediately out of 22, subsequent placement, changed submissions, dropped responses and denied follow-up reads. Five signed acknowledgements arrived once each. Replaying all five preserved stock and acknowledgement counts. |
| Upgrade | The Life migration applied to an isolated paired installation. Both migration queues were empty afterward. Identity, schema, cutover and reciprocal pairing checks passed. |

## Production limits

No DigitalOcean deployment, production database access, outbound email test or production timing measurement took place. The authorized production HTTP 403 was not reproduced. Restricted access produced 403. A repeat international receipt reproduced a misleading HTTP 409 after commit. Retrying now returns the saved result. A simulated permission denial on the follow-up read also preserved the saved receipt.

An early local Analytics opening encountered a transient optional-widget 503. A repeat run displayed the dashboard without a widget error. Tab switching itself did not launch a widget request. These checks do not establish the cause of intermittent production connectivity failures.
