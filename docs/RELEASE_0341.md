# APEX GEN2 0341 · Notifications → View all

17 December 2026 · Complete release based on 0340

## Local update

Close APEX after saving open work. Extract the complete build to a new folder. Keep the same private root .env, database connections and signing keys. Use the normal SETUP_APEX.bat for a fresh environment, then RUN_APEX.bat. Reopen the application in the browser. A fully upgraded 0337–0340 pair needs no schema change. Do not reset or recreate either database. For DigitalOcean follow DIGITALOCEAN_DEPLOY.md. Existing stage 2 installations keep their App Spec and migration guard.

## Findings and correction

The reported symptom appeared after clicking View all in both workspaces. Ordinary 0340 test records opened locally even in queues above 4,100 actions. The original workstation, failing request traceback and database contents were unavailable. The exact trigger on that installation remains unconfirmed.

In isolated tests, PostgreSQL accepted an infinite read timestamp that the Python driver could not load as a datetime. On 0340 a single affected row in either workspace reproduced the full-page error with HTTP 500. A separately simulated unavailable layout also produced that error. In Healthcare, ten test actions linked to missing inventory receipts triggered 70 individual receipt lookups for the page and 30 for the feed.

- The list and bell now read only the columns needed for the requested page. PostgreSQL determines whether each occurrence belongs in the bell using the same comparison as the badge. Dates outside the supported display range remain in the database and are omitted from date display. Locking and acknowledgement do not require decoding historic timestamps.
- Healthcare resolves inventory display labels in a single query limited to typed receipt IDs on the authorized page. Missing receipts retain the notification text. An action with no usable record ID links to its authorized queue. Life uses its own application models and connection.
- View all closes the bell even in an existing Notifications tab. The full list keeps pending actions after Clear All. Reopened actions can return to the bell. Viewing the list never acknowledges the records.
- A template or route rendering failure after a successful authorized read can show a basic list with record links, paging and Retry full view. A failed initial page component can open this list once using a fresh authenticated GET. The basic list does not run scripts, stream updates or provide bulk controls. Return to the full view for live updates and Clear All. The normal error handling still applies to inaccessible workspaces and unavailable databases.
- The update preserves the 0340 deployment configuration, migrations, signed communication, recovery interval, business data, top bar and workspace tabs. No recurring notification reads were added.

## Verification

Local checks used Chromium, isolated PostgreSQL databases, the threaded Werkzeug server and Gunicorn. Healthcare and Life used different local identities under the same login. No live records were accessed.

- Both workspaces opened the full list. Tests covered 4,164 pending Healthcare actions and 4,152 Life actions, mixed seen and unseen entries, first and last pages, category filtering, page sizes, invalid sizes and an out-of-range page.
- With the injected read timestamp, the list and feed returned 200 in each workspace and individual opens redirected successfully. Ten missing Healthcare receipt links required one query each for the list and feed. A simulated template failure returned the authorized ten rows. Blocking initial_render.js retained the same filtered page of 25 rows in basic view. Next page and Retry full view worked in both workspaces.
- Clear All in the panel and full page, unread counts across tabs and sessions, reopened actions, delayed retries, CSRF rejection, other recipients and unauthorized providers were checked. Bulk acknowledgement preserved the pending count and the tested business action identifiers and state.
- This is a local validation of the notification changes. It does not establish performance or cutover outcomes on the live App Platform service. If a failure persists, retain the workspace, request time and sanitized exception class for notifications.list_notifications. Do not share credentials, cookies or database URLs.
