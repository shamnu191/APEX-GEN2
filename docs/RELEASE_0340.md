# APEX GEN2 0340 · Clear All

17 December 2026 · Sierra Healthcare and Sierra Life

### What changed

The change to an Action Required notification center in 0337 removed the old bulk read control. The server still supported acknowledgements, but the badge counted every pending action regardless of whether the user had read it. This release restores **Clear All** in the upper right of the bell panel and next to **Action Required** on the full Notifications page.

- Clear All acknowledges all pages and categories for the current user in the current workspace. The bell counts unseen pending notifications and hides a zero badge. Already read notices, including those opened individually, stay available under **View all** while the action remains pending.
- The full page labels entries **In bell** or **Seen**. It retains all authorized unfinished work. Sierra Life now displays its stored notification title, message and reference in the full list using the same fields as its bell.
- New actions and reopened actions appear in the bell. A stale Clear All request is limited to the notification snapshot supplied with the click. Acknowledgement is stored in the existing PostgreSQL read fields. The current user's other sessions receive a change signal after commit through the existing event channel.
- Clear All does not approve or complete a task, remove notification history, change other recipients' notifications or mark a separate Sales PO receipt as viewed. Delivery Request floating alerts and automatic resolution retain their existing rules.

### Local verification

Gunicorn, Chromium and two isolated PostgreSQL databases were used for the following checks with synthetic records.

- Cleared 64 Healthcare notifications and 52 Life notifications from the second page. Both badges disappeared. All pending actions remained in the full list. The underlying notification identities, state, source-event identities and action timestamps stayed intact.
- Confirmed that another recipient and a provider outside the user's grants remained untouched. Tested a shared login with a different local Life ID. Verified both full-page controls and notification text, including Life titles and references.
- Tested two tabs, a second authenticated browser session, page refresh, a double click, single acknowledgement, new and rolled-back events, a reopened action using its previous ID and a delayed replay. Missing CSRF and mismatched recipient requests were rejected.
- Verified JavaScript syntax, packaging integrity and the retained deployment configuration. The release gate checks local and cloud migration sources, the Life UOM catalogue and the App Spec schema.

### Deployment

This package continues 0339. No new schema, permission, environment or App Spec settings are required on a fully deployed 0339 release. See [DigitalOcean deployment](../DIGITALOCEAN_DEPLOY.md). Save open edits and refresh once after deployment to pick up the new controls. The original 0339 loader, icons, Home and workspace tab handling are unchanged. This release has not been deployed to or tested on the live DigitalOcean application.
