# APEX GEN2 0358 · ASN Booking filters and Tasks

21 December 2026 · Baseline 0357 DigitalOcean · Application and static assets only

## Healthcare · Operations → ASN Booking

The previous page rendered the submitted item key as a label and read a single value from each field. The register now submits repeated facility names and permanent item IDs. Labels come from authorized ASN lines. Selection works with punctuation in a facility name and with an item ID larger than the JavaScript safe integer limit. Item IDs stay strings in the browser.

- Enter beside Clear and keyboard Enter in the register use the same GET submission. The shared Enter-only behavior in other modules is unchanged.
- Open either dropdown for up to 80 distinct choices at a time. More choices continues the last committed dropdown search. Enter in its search box searches only that list. Empty the box and press Enter to restore the available choices. The opposite draft selection and the other applied register criteria constrain the choices. Reopening shows checked names.
- Checkbox changes and Clear selection stay local. Clear beside Enter resets the draft. Use Enter to apply it. The existing toolbar Clear Filters resets and submits in one step.
- The option cache is local to the current document. It keeps at most eight first pages for up to a minute, checked on demand. A register refresh, save or workspace transition clears those entries. No polling or persistent transaction cache was added.
- A line must pass access checks and all active line criteria together. A header counts once even if several of its lines qualify. Pagination, summary, card refresh after editing and the two export sheets carry the applied selections. An unsubmitted draft leaves those results unchanged.

## Healthcare and Life · Tasks

My Tasks, Assigned by Me and Team Tasks each open on Unresolved. Overdue includes unresolved tasks due before the current Riyadh business date. All includes the full authorized result after applying other filters. A direct link to a completed or former assignment opens All so the selected record remains accessible.

The two current task schemas represent pending work with Open and In Progress. A former assignee sees the task as resolved in My Tasks. Its original creator can still see the outstanding work in Assigned by Me. The quick counts use the same per-view status and filtered query as the cards, before paging. Changing the quick view returns to page one and leaves draft searches unsubmitted. The Due Today quick tab is removed. Due-today labels remain on the cards. The earlier response fields remain available to open 0357 clients.

## Local verification

The checks used two isolated PostgreSQL databases, synthetic business records, Flask request contexts and Chromium. The browser harness supplied test identities. ASN reads used the Flask routes. The Tasks browser harness connected the actual task template and assets to the list and detail functions with the same PostgreSQL fixtures.

- With two facilities and two items, the administrator saw 16 distinct ASNs and 17 lines totaling 170 units. A restricted supervisor saw 15 ASNs and 16 lines totaling 160 units. Register IDs across two pages, status totals, ASN Summary and ASN Batch Details agreed. A mixed header could not satisfy facility and item conditions on different lines. A hidden sibling and an unrelated master item were excluded.
- Verified both directions of linking, status and PO-line restrictions, duplicate selections, a 64-bit item ID, literal percent and underscore search, checked names across searches, 99 facilities over two option pages, item 304 by name, reload, history, summary, export links and both Clear controls. Invalid and out-of-range item keys returned HTTP 400.
- Chromium request tracing measured one register request per main button click or keyboard search and one option request per dropdown search. Typing, pausing, simulated paste, deletion and checkbox changes produced zero search requests and zero corresponding SQL calls. Reopening an unchanged list reused its loaded options.
- On each workspace the My Tasks fixture had 13 unresolved, 2 overdue and 17 total. Assigned by Me had 14, 2 and 17. Team Tasks had 16, 3 and 19. Reopening a resolved past-due task raised My Tasks to 14 unresolved and 3 overdue with 17 total. Resolving it again restored the earlier counts. A user without Team Tasks access was denied.
- Checked due today, future and missing deadlines, closure, cancellation, reassignment, priority, status, text filters, page boundaries and immediate tab changes with unsent text. Healthcare used a replacement assignee. Life used removal from a shared assignment. The three tabs and counts fit the tested 326, 360 and 420 pixel queue widths in both workspaces.
- A booked quantity change from 1,056 to 1,000 released 1,056 allocated units. Replaying the save did not release or post again. Restoring 1,056 and allocating 600 and 456 again preserved sibling bookings, physical stock, remarks and the per-batch Excel breakdown. All mutations were confined to the local test databases.

## Deployment

Use the existing Stage 2 GitHub deployment and keep automatic migration limited to PRE_DEPLOY. The App Spec in `deploy/app.yaml`, migration histories, database identities, workspace isolation, signing and worker configuration are unchanged. Retain the live bindings and keys. There is no new revision, data conversion or configuration upload. Reverting the application to 0357 uses the same schema. The prior static asset revisions are recognized by 0358.

The read-only paired gate accepted Healthcare cloud head `20261220_0354_qty` and Life head `life_0052_direct` with no schema problems. Local `/healthz` and `/readyz` returned HTTP 200, with the readiness response identifying build 0358. The tested 0357 asset URLs redirected to the corresponding current assets in both workspaces. The App Spec passed the included schema checks and doctl 2.19.0 schema-only validation.

The checks do not cover a live DigitalOcean rollout, production records, external email delivery, a federated sign-in round trip or physical mobile keyboards. No live deployment was performed.
