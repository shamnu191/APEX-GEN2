# APEX GEN2 0328

Apply both forward histories using the existing pre-deploy command. Keep both workspaces on the same release. Existing pairing and signing keys are required. Keep the intercompany worker enabled.

Healthcare Item Master now keeps Stock UOM separately from Factory Order UOM. Existing raw materials start with a blank stock unit. New non-raw items default to PCS. Selecting the initial stock unit does not change quantities. The Excel template accepts standard catalogue codes in its optional Stock UOM column. Use the Item Master editor to register custom units.

The Healthcare worker publishes bounded signed raw material pages including supplier identity. Life preserves existing links and established units. Where both classifications use one source code, a distinct internal raw code avoids the Life unique code constraint. The raw list displays the source code. Check discrepancies before moving stock. Only undispatched legacy request lines can be reconciled automatically. Their original unit is retained. Already-dispatched lines retain their original evidence.

Healthcare stock issues and requests use whole source units. Metric receipts and location placement support decimals up to nine places subject to exact conversion. Kilograms, grams and milligrams can convert within mass. Litres and millilitres can convert within volume. For packages and custom units an identical verified identity is required. The Life receipt records the source unit, stock unit, factor and both good quantities. No historical quantity is rescaled.

Back up both databases before migration. Changes to receipt numeric column types can require exclusive table locks. Recovery from a failed rollout should preserve both histories together.
