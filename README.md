# APEX GEN2 0222

Complete two-workspace application based on APEX 0221. For local setup, read [START_HERE.md](START_HERE.md). For DigitalOcean deployment, read [DIGITALOCEAN_UPDATE_0222.md](DIGITALOCEAN_UPDATE_0222.md) and [DIGITALOCEAN_DEPLOY.md](DIGITALOCEAN_DEPLOY.md).

- Create Auto Allocation includes **Download Booking Template** and **Upload Excel**. Uploaded exact quantities use the existing FEFO review, drafts and Confirm & Book workflow.
- Inventory Download includes current physical stock, including uncleared expired lots and expired returns. Both worksheets contain numeric **Shelf Life Percentage** immediately after **EXP Date**.
- Inventory → **Expired Return** receives multiple expired items/batches, captures Area and Customer Name, and allocates each batch fully into actual Warehouse locations before confirmation.
- Expired returns immediately appear in Expired Stock and remain in the physical export until cleared. Normal operational Inventory and stock pickers continue excluding expired goods.

Healthcare requires migration `20261125_0222_expired_return` in its existing selected local or cloud history. Sierra Life remains on its independent migration history, unchanged at `life_0011_proposal_terms`. Existing DigitalOcean components and timeout settings are retained. Packaging does not deploy the release or modify databases.
