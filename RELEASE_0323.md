# APEX GEN2 0323

Complete application update from APEX 0322.

- Factory Finished Products is a read-only production, inventory and receipt tracker.
- Eligible existing completed stock is visible from Warehouse without another Factory Delivery action.
- Healthcare factory requests can exist before stock is ready and retain exact signed source identities.
- Supported historical request failures use bounded authenticated reconciliation without duplicate stock or dispatch.
- Warehouse retains partial and multiple-item dispatch; signed Healthcare receipts update the Life lifecycle.
- Centralized cache dependencies include the authoritative physical stock and request changes.
- Administrator Quarantine, Release to Inventory, GL layout and password-reset corrections are retained.

Healthcare local/cloud head: `20261214_0323_dispatch`.

Sierra Life head: `life_0038_dispatch_repair`.

Read [the complete release and verification report](docs/RELEASE_0323.md), [operating sequence](docs/FactoryFlow-Operations.md), [startup instructions](START_HERE.md) and [DigitalOcean configuration](DIGITALOCEAN_DEPLOY.md).
