# APEX GEN2 0176 — ERP-Sized Ribbon Launcher

This is one complete APEX GEN2 application ZIP based on the 0175 full source. It corrects the Modern Modules ribbon display in **both** Sierra Healthcare and Sierra Life.

- Modern Modules decorative SVG now spans about 310 px on desktop, rather than 460–620 px; the visual artwork is 38 px tall rather than 66 px.
- The Modules label uses 13.5 px Aurora header typography rather than 26 px. On smaller screens both scale down further.
- The actual launcher hit target remains 145 × 36 px and stays at the saved Left / Center / Right position.
- The existing launcher dialog, modules/permissions, hover/focus-only tooltip, My Profile live preview and historical Classic Line remain in place.
- The base templates reference `launcher_customization.css?v=0176-erp-scale` so the browser does not reuse outdated styling.

## Local installation

1. Extract into a fresh folder; do not overwrite your working source blindly.
2. Preserve the existing root `.env`, uploads and signing keys outside the ZIP.
3. If needed run `SETUP_APEX.bat`, then `APEX_UPDATE.bat --check-only` and follow its safe database verification procedure.
4. After compatibility checks succeed, start with `RUN_APEX.bat`.

There is **no new database migration or dependency**. The existing PostgreSQL profiles, migrations, business code and DigitalOcean components remain unchanged. The 0176 change was verified using isolated browser fixtures, not live production ERP data.
