/* Whole-unit stock quantities and canonical allocation serialization shared by
   the Warehouse editor. The server independently validates every value. */
(function (root, factory) {
  "use strict";
  const rules = factory();
  if (typeof module === "object" && module.exports) module.exports = rules;
  else root.ApexStockQuantities = rules;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";
  const MAX = 9223372036854775807n;
  function quantity(value, label = "Quantity", allowZero = false) {
    const raw = String(value ?? "").trim();
    if (!/^\d+$/.test(raw)) throw new Error(`${label} must be a whole number.`);
    const result = BigInt(raw);
    if (result > MAX || result < (allowZero ? 0n : 1n)) {
      throw new Error(
        `${label} must be ${allowZero ? "zero or " : ""}positive and within the supported range.`,
      );
    }
    return result;
  }
  function identity(value, label) {
    const raw = String(value ?? "");
    if (!/^[1-9]\d*$/.test(raw) || BigInt(raw) > MAX) {
      throw new Error(`Select a valid ${label}.`);
    }
    return raw;
  }
  function total(allocations) {
    return (allocations || []).reduce((sum, row) => {
      const raw = String(row.quantity ?? "");
      return sum + (/^\d+$/.test(raw) ? BigInt(raw) : 0n);
    }, 0n);
  }
  function available(source, otherSelections = []) {
    const balance = quantity(
      source.available_qty,
      "Eligible Available Quantity",
      true,
    );
    const reserved = otherSelections
      .filter(
        (row) => String(row.allocation_id) === String(source.allocation_id),
      )
      .reduce((sum, row) => sum + total([row]), 0n);
    return balance > reserved ? balance - reserved : 0n;
  }
  function cleanItem(item) {
    const seen = new Set();
    const allocations = (item.allocations || []).map((source) => {
      const allocationId = identity(
        source.allocation_id,
        "stock Batch / Location source",
      );
      if (seen.has(allocationId))
        throw new Error(
          "The same Batch / Location source is duplicated within this Item.",
        );
      seen.add(allocationId);
      const row = {
        allocation_id: allocationId,
        quantity: String(quantity(source.quantity, "Selected batch quantity")),
      };
      // Source metadata is a consistency hint. Canonical allocation_id remains
      // authoritative; the backend verifies supplied IDs against that record.
      if (source.inventory_id != null)
        row.inventory_id = identity(source.inventory_id, "stock batch");
      if (source.location_id != null)
        row.location_id = identity(source.location_id, "Warehouse / Location");
      return row;
    });
    if (!allocations.length)
      throw new Error("Select at least one actual stock batch.");
    const amount = total(allocations);
    if (amount > MAX)
      throw new Error(
        "The selected physical quantity exceeds the supported range.",
      );
    return {
      item_id: identity(item.item_id, "Item"),
      quantity: String(amount),
      allocations,
    };
  }
  return Object.freeze({ quantity, total, available, cleanItem });
});
