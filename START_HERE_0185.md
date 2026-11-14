# APEX GEN2 0185 — Thin Top Bar complete source

This folder contains the complete APEX GEN2 0185 application, with the compact
Modern Modules launcher presentation in Sierra Healthcare and Sierra Life.
Keep your existing global Aurora ERP design system and workflows. The update
changes the layout of the header Modules trigger and its My Profile preview;
it does not introduce new database migrations.

For DigitalOcean **use `DIGITALOCEAN_UPDATE_0185.md` first**. For fresh local
source use a separate new folder, your existing local `.env` outside GitHub,
and the normal `RUN_APEX.bat`/development startup workflow. Do not accidentally
point local tools at the production database. Preserve both migration histories.
