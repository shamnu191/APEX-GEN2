# APEX GEN2 0381 · Phone and tablet release

This application continues the complete 0380 DigitalOcean distribution. The two workspaces use their existing authentication, independent PostgreSQL sessions, signed messaging, permissions and business records. There are no new migrations, document policies, inventory writes on page entry or deployment-time layout changes.

## Start here

Tap the avatar, account name or Profile to open My Profile. Back returns to the retained APEX view. Under Device Preferences, Automatic adapts to the device and available space. Mobile can be used to inspect the compact interface on a desktop. Desktop retains the normal desktop interface. A narrow device in Desktop mode offers a way to restore Automatic. Install APEX uses the existing browser installation flow or shows platform guidance. Installation does not enable offline transaction posting.

The phone layout separates a list from its selected record. Back returns to the queue. On larger tablets the list and detail can stay together. Open the page tools for additional commands. Wide grids scroll locally. Invoice items show the code and full name with permitted quantities and financial fields. Tap a line for detail and use the arrows for adjacent lines. Sales PO links continue to use the selected record. The permission checks for financial values still apply.

Healthcare receipt references are shown once, without separating the characters. Life inventory cards distinguish the physical quantity from available stock. Receipt batch corrections and their existing eligibility checks are described in [0380](RELEASE_0380.md).

## In the warehouse

Search using an item, batch or location. Submit the search and use Previous and Next to inspect matches. Tap a shelf, expand its information and open a batch. Drag to orbit, pinch to zoom and move two fingers together to pan. Use Full View for more room. The map retains the existing camera and warehouse tools. If rendering fails, use authorized location lookup or retry. Moving the camera never posts a relocation.

Use the relocation review to verify the location, destination, quantity and reason before confirming. Setup and designer operations still require their respective permissions. Opening a layout is read-only until the user deliberately edits and saves it. Keep draft, discard and publication decisions separate.

## DigitalOcean rollout

1. Retain the current Stage 2 configuration, encrypted bindings, stable signing and session keys, database identities, domains, capacity and network settings. The maintained App Spec is in `deploy/app.yaml`. No replacement YAML or special migration flag is needed for the 0380 to 0381 upgrade.
2. Deploy the complete application through the existing repository integration. Let PRE_DEPLOY validate both targets. Keep automatic migration confined to that job. The schema histories and heads are unchanged from 0380. Do not stamp either database.
3. Require successful pairing, a healthy process on `/healthz` and readiness on `/readyz`. Keep the previous release serving until readiness and respect the existing drain period. Retain all worker and shutdown settings. The prior static asset revisions for both workspaces are recognized during replacement.
4. On a staging pair check an existing session in each workspace, Profile and Back, a loaded tab, a split receipt, restricted invoice access, location search and a handset using the installed app. Confirm that published geometry and positions match the existing warehouse. No stock movement is necessary for this check.
5. If the candidate fails, keep the working instance in service. For rollback after cutover, redeploy the complete 0380 release with the same bindings and schema. Keep both databases and their committed data intact. Refresh open tabs after saving any drafts to obtain the matching assets.

[Local verification, coverage and outstanding device checks](QA_0381.md)

