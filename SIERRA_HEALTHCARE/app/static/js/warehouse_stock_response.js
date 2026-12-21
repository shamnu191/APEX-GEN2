/* Healthcare Warehouse stock response. One state owner per canonical DRQ line;
   stock allocation IDs are authoritative and remain decimal strings. Nothing in
   this editor reserves or moves physical stock. Both preparation routes use it. */
(() => {
  "use strict";
  const configNode = document.getElementById("groupOfferConfig");
  if (!configNode) return;
  const cfg = JSON.parse(configNode.textContent),
    $ = (id) => document.getElementById(id),
    root = $("groupOffer");
  const esc = (v) =>
    String(v ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
  const clone = (v) => JSON.parse(JSON.stringify(v));
  const MAX = 9223372036854775807n,
    whole = (v) => (/^\d+$/.test(String(v ?? "")) ? BigInt(String(v)) : 0n);
  const fmt = (v) =>
    v === null || v === undefined ? "—" : whole(v).toLocaleString();
  const number = window.ApexStockQuantities.quantity;
  const uuid = () => {
    if (crypto.randomUUID) return crypto.randomUUID();
    const b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 15) | 64;
    b[8] = (b[8] & 63) | 128;
    return [...b]
      .map(
        (v, i) =>
          ([4, 6, 8, 10].includes(i) ? "-" : "") +
          v.toString(16).padStart(2, "0"),
      )
      .join("");
  };
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const replacementAllowed = cfg.replacementAllowed === true,
    privateRequest = cfg.requestType === "PRIVATE";
  const shortageFallback =
    !replacementAllowed &&
    cfg.requestMode === "ORIGINAL_ONLY" &&
    ["PO_DELIVERY", "CELIAC"].includes(cfg.requestType);
  const approval = window.ApexResponseApproval.mount(cfg);
  const originals = [...document.querySelectorAll("[data-original]")].map(
    (el) => ({
      id: String(el.dataset.original),
      item_id: String(el.dataset.itemId),
      po: el.dataset.po,
      line: el.dataset.line,
      uom: el.dataset.uom || "",
      requested: whole(el.dataset.requested),
      remaining: whole(el.dataset.remaining),
      eligible: whole(el.dataset.eligible),
      item: {
        item_id: String(el.dataset.itemId),
        item_name: el.dataset.name,
        item_code: el.dataset.code,
        nupco_code: el.dataset.nupco || "",
      },
      el,
    }),
  );
  const byId = (id) => originals.find((o) => o.id === String(id));
  let serial = 0;
  const newItem = (source = {}, kind = "replacement") => ({
    uid: `stock-${++serial}`,
    kind,
    item_id:
      source.item_id == null && source.id == null
        ? ""
        : String(source.item_id ?? source.id),
    item: {
      item_name: source.item?.item_name ?? source.item_name ?? "",
      item_code: source.item?.item_code ?? source.item_code ?? "",
      nupco_code: source.item?.nupco_code ?? source.nupco_code ?? "",
    },
    allocations: (source.allocations || []).map((a) => ({
      ...a,
      allocation_id: String(a.allocation_id),
      quantity: String(a.quantity ?? ""),
    })),
    picks: (source.picks || []).map((a) => ({
      ...a,
      allocation_id: String(a.allocation_id),
      quantity: String(a.quantity ?? ""),
    })),
    addMessage: "",
    addError: "",
    stock: null,
    warehouse: "",
    location: "",
    loading: false,
    error: "",
    query: "",
    page: 1,
    searchSeq: 0,
    stockSeq: 0,
  });
  const lines = new Map(
    originals.map((o) => [
      o.id,
      {
        id: o.id,
        selected: false,
        mode: replacementAllowed ? "" : "original",
        satisfy: "",
        reason: "",
        comment: "",
        open: true,
        original: newItem(o.item, "original"),
        replacements: [],
        suggestions: [],
        fallback: false,
      },
    ]),
  );
  const context = new Map(
    Object.entries(cfg.celiacValidation || {}).map(([id, row]) => [
      String(id),
      row,
    ]),
  );
  const availability = new Map(
    Object.entries(cfg.originalAvailability || {}).map(([id, v]) => [
      String(id),
      whole(v),
    ]),
  );
  let groups = [],
    stage = 1,
    busy = false,
    sent = false,
    reviewed = false,
    showErrors = false,
    draftControls = null,
    checking = false,
    submissionKey = uuid(),
    draftTimer = null,
    preparedSignature = "",
    authoritativeCoverage = null;
  let deliveryTiming = { choice: "", mode: "", from: "", to: "", reason: "" };
  const requestedTiming = cfg.editor.delivery_timing?.requested || null;
  const cycleSuffix = Number(cfg.editor.workflow_cycle || 1) > 1 ? `:cycle-${cfg.editor.workflow_cycle}` : "";
  const draftKey = `apexWarehouseDraft:${cfg.workspace}:${cfg.actorId || "fixture"}:${cfg.requestId}:${cfg.editor.version || 0}${cycleSuffix}`,
    legacyKey = cycleSuffix ? draftKey : `apexWarehouseDraft:${cfg.actorId || "fixture"}:${cfg.requestId}:${cfg.editor.version || 0}`;
  let storage;
  try {
    storage = window.ApexWorkspaceStorage?.session || window.sessionStorage;
  } catch (_) {
    // Privacy settings can deny access to the browser's storage getter itself.
  }
  if (!storage)
    storage = {
      getItem: () => null,
      setItem: () => {
        throw new Error("Browser draft storage is unavailable.");
      },
      removeItem: () => {},
    };
  const quantity = (item) =>
    window.ApexStockQuantities.total(item?.allocations);
  const pickedQuantity = (item) =>
    window.ApexStockQuantities.total(item?.picks);
  const groupFor = (id) =>
    groups.find((g) =>
      g.originals.some((o) => o.request_line_id === String(id)),
    );
  const groupIds = (g) => g.originals.map((o) => o.request_line_id);
  const sourceName = (a) =>
    `${a.batch || a.batch_number || "Batch"} / ${a.location || a.location_name || a.main_location || "Warehouse location"}`;
  const isOriginal = (l) =>
    ["original", "mixed"].includes(l.mode) || Boolean(groupFor(l.id));
  const lineItems = (l) => [
    ...(isOriginal(l) ? [l.original] : []),
    ...(!groupFor(l.id) && ["replacement", "mixed"].includes(l.mode)
      ? l.replacements
      : []),
  ];
  const allItems = () =>
    [...lines.values()]
      .flatMap(lineItems)
      .concat(groups.flatMap((g) => g.items));
  const originalQty = (l) => (isOriginal(l) ? quantity(l.original) : 0n);
  const replacementCoverage = (l) => {
    const g = groupFor(l.id);
    if (g)
      return g.items.some((item) => quantity(item) > 0n)
        ? whole(
            g.originals.find((o) => o.request_line_id === l.id).qty_to_satisfy,
          )
        : 0n;
    if (
      ["replacement", "mixed"].includes(l.mode) &&
      l.replacements.some((i) => quantity(i) > 0n)
    ) {
      const target = whole(l.satisfy),
        direct = originalQty(l);
      return target > direct ? target - direct : 0n;
    }
    return 0n;
  };
  const covered = (l) => originalQty(l) + replacementCoverage(l);
  // Live coverage treats pending edits as an upsert of the prepared source.
  // The prepared payload remains unchanged until Add to Response is pressed.
  function coverageRows(includePicks = false) {
    const selectedSources = new Map(), stockErrors = new Set();
    const itemRows = new Map(allItems().map(item => {
      const merged = new Map(item.allocations.map(a => [String(a.allocation_id), a]));
      if (includePicks) item.picks.forEach(a => merged.set(String(a.allocation_id), a));
      const sources = [...merged.values()];
      for (const source of sources) {
        const id = String(source.allocation_id), live = item.stock?.find(a => String(a.allocation_id) === id);
        let amount;
        try { amount = number(source.quantity); } catch (_) { stockErrors.add(item); continue; }
        if (item.error || item.loading || !live || !/^[1-9]\d*$/.test(String(live.location_id)) || !live.inventory_id) stockErrors.add(item);
        const prior = selectedSources.get(id) || {quantity:0n, items:[], available:whole(live?.available_qty)};
        prior.quantity += amount; prior.items.push(item);
        if (whole(live?.available_qty) < prior.available) prior.available = whole(live?.available_qty);
        selectedSources.set(id,prior);
      }
      return [item,sources];
    }));
    for (const source of selectedSources.values()) if (source.quantity > source.available) source.items.forEach(item => stockErrors.add(item));
    return originals.map(o => {
      const l=lines.get(o.id), g=groupFor(o.id), direct=isOriginal(l) ? window.ApexStockQuantities.total(itemRows.get(l.original)) : 0n;
      const replacements=g ? g.items : ["replacement","mixed"].includes(l.mode) ? l.replacements : [];
      const physical=replacements.reduce((n,item) => n + window.ApexStockQuantities.total(itemRows.get(item)),0n);
      const hasReplacement=physical > 0n;
      // A collective substitution has a declared original requirement but no
      // product conversion ratio. Do not turn physical replacement units or a
      // typed Quantity to Satisfy into a verified percentage.
      const target=g ? whole(g.originals.find(row => row.request_line_id === o.id)?.qty_to_satisfy) + direct : whole(l.satisfy);
      const active=[...(isOriginal(l) ? [l.original] : []),...replacements];
      const targetInvalid=!g && (replacementAllowed || l.fallback) && (direct>0n || hasReplacement) && (window.ApexDeliveryCoverage.decimal(l.satisfy)===null || target<=0n || target>o.eligible || direct>target);
      const invalid=Boolean(contextError(o) || l.serverError) || active.some(item => stockErrors.has(item)) || direct > o.eligible || targetInvalid || (hasReplacement && (target <= direct || target > o.eligible));
      return {id:o.id,item_id:o.item_id,item_name:o.item.item_name,item_code:o.item.item_code,requested:String(o.requested),covered:String(direct),valid:!invalid,comparable:!hasReplacement,note:hasReplacement ? 'Collective substitution — equivalence not defined' : ''};
    });
  }
  function coverageSummary(includePicks = false) {
    const rows=coverageRows(includePicks), replacement=rows.some(row => row.comparable === false);
    return window.ApexDeliveryCoverage.summary(rows,{kind:'response',collective:replacement,has_replacement:replacement,proposed_item_count:allItems().filter(item => quantity(item)>0n || (includePicks && pickedQuantity(item)>0n)).length});
  }
  function refreshCoverage() {
    if (!window.ApexDeliveryCoverage) return null;
    // Keep one live indicator beside the work it describes. Moving this same
    // node preserves the canonical renderer and avoids duplicate announcements.
    const host = $('stockWorkflowCoverage');
    const slot = $(stage === 1 ? 'stockSelectionCoverage' : stage === 2 ? 'stockPreparationCoverage' : 'stockReviewCoverage');
    if (host && slot && host.parentElement !== slot) slot.append(host);
    const pending=stage===2 && allItems().some(item => item.picks.length);
    const value=stage===1 ? window.ApexDeliveryCoverage.available(originals.map(o => ({id:o.id,item_id:o.item_id,item_name:o.item.item_name,item_code:o.item.item_code,requested:String(o.requested),available:availability.has(o.id) ? String(availability.get(o.id)) : null,valid:!contextError(o)}))) : stage===3 && authoritativeCoverage ? authoritativeCoverage : coverageSummary(pending);
    window.ApexDeliveryCoverage.render(host,value,{showLines:true,note:stage===1 ? (value.message || 'Eligible stock is an availability estimate, not a prepared response.') : pending ? 'Includes pending batch edits. Use Add to Response to apply them.' : (value.message || (stage===3 ? (sent ? 'Saved Warehouse response coverage.' : 'Validated proposal. Send Warehouse Response to save.') : 'Stock added to this response; no Inventory movement is made.'))});
    // Single-line quantities are already calculated by the same canonical
    // coverage object. Never total raw quantities of different products here.
    const measured = value.lines?.length === 1 ? value.lines[0] : null;
    if (host && stage !== 1 && measured && measured.percent != null && measured.requested != null && measured.covered != null && measured.uncovered != null) {
      const original = originals.find(o => o.id === measured.request_line_id) || (originals.length === 1 ? originals[0] : null);
      const unit = original?.uom ? ` ${original.uom}` : '';
      const quantities = document.createElement('div');
      quantities.className = 'stock-live-summary stock-coverage-quantities';
      for (const [label, quantity] of [['Requested', measured.requested], [pending ? 'Live Prepared' : 'Warehouse Proposed', measured.covered], ['Uncovered', measured.uncovered]]) {
        const item = document.createElement('span'), amount = document.createElement('strong');
        item.append(`${label}: `);amount.textContent = `${fmt(whole(quantity))}${unit}`;item.append(amount);quantities.append(item);
      }
      host.append(quantities);
    }
    return value;
  }
  const reserved = (aid, item) =>
    allItems()
      .filter((i) => i !== item)
      .flatMap((i) => i.allocations)
      .filter((a) => a.allocation_id === String(aid))
      .reduce((n, a) => n + whole(a.quantity), 0n);
  const ownerForItem = (item) => {
    for (const l of lines.values())
      if (l.original === item || l.replacements.includes(item))
        return {
          line: l,
          rid: l.id,
          kind: item === l.original ? "original" : "replacement",
          fallback: l.fallback,
        };
    for (const g of groups)
      if (g.items.includes(item))
        return {
          group: g,
          rid: g.originals[0].request_line_id,
          kind: "replacement",
          fallback: g.original_only_stock_proposal === true,
        };
    return null;
  };
  const selected = () => originals.filter((o) => lines.get(o.id).selected);
  function fail(message) {
    $("groupError").textContent = message || "";
    $("groupError").hidden = !message;
    if (message) $("groupError").scrollIntoView({ block: "nearest" });
  }
  function lineFail(id, message) {
    const l = lines.get(String(id));
    if (l) l.serverError = message;
    refreshSummary();
    const section = document.querySelector(`[data-stock-line="${id}"]`);
    if (section) {
      section.open = true;
      section.scrollIntoView({ block: "nearest" });
    }
  }
  function changed() {
    if (sent) return;
    submissionKey = uuid();
    reviewed = false;
    authoritativeCoverage = null;
    approval.invalidate();
    for (const l of lines.values()) l.serverError = "";
    scheduleDraft();
    refreshSummary();
  }
  function scheduleDraft() {
    clearTimeout(draftTimer);
    draftTimer = setTimeout(saveDraft, 160);
  }
  async function api(url, options = {}) {
    let response;
    try {
      response = await fetch(url, {
        credentials: "same-origin",
        cache: "no-store",
        ...options,
        headers: {
          Accept: "application/json",
          "X-CSRFToken": csrf,
          ...options.headers,
        },
      });
    } catch (error) {
      if (error.name === "AbortError") throw error;
      throw Error(
        "The server could not be reached. Your selections are retained; retry when the connection is available.",
      );
    }
    const type = response.headers.get("content-type") || "";
    if (!type.includes("application/json"))
      throw Error(
        `The server returned an unexpected response (HTTP ${response.status}). Your selections are retained. ${response.status === 401 || response.status === 403 ? "Check your session and permissions." : "Retry or contact your administrator with this status."}`,
      );
    let data;
    try {
      data = await response.json();
    } catch (_) {
      throw Error(
        `The server returned an invalid JSON response (HTTP ${response.status}). Your selections are retained.`,
      );
    }
    if (!response.ok || data.ok === false) {
      applyContext(data);
      const error = Error(
        data.error ||
          data.message ||
          `The request failed (HTTP ${response.status}). Your selections are retained.`,
      );
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }
  function contextError(o) {
    const c = context.get(o.id);
    if (c?.error && c.kind !== "stock") return c.error;
    if (cfg.requestType === "CELIAC") {
      if (c && c.requested_qty == null)
        return "The selected box denomination is not configured for this item.";
      const n = c?.requested_qty == null ? o.requested : whole(c.requested_qty);
      if (n > o.remaining)
        return `Requested Quantity ${fmt(n)} exceeds Remaining Eligible Quantity ${fmt(o.remaining)} by ${fmt(n - o.remaining)}.`;
    }
    return "";
  }
  function applyContext(data = {}) {
    const current = data.celiac_validation || data.celiacValidation;
    if (current) {
      context.clear();
      Object.entries(current).forEach(([id, c]) => context.set(String(id), c));
    }
    for (const e of data.line_errors || []) {
      const id = String(e.request_line_id),
        l = lines.get(id);
      if (l)
        l.serverError =
          e.error || e.message || "Review this item’s stock selections.";
    }
    for (const o of originals) {
      const c = context.get(o.id),
        r = data.remaining_by_line?.[o.id] ?? c?.remaining_eligible_qty;
      if (r != null) {
        o.remaining = whole(r);
        o.eligible = o.remaining < o.requested ? o.remaining : o.requested;
        o.el.dataset.remaining = String(o.remaining);
        o.el.dataset.eligible = String(o.eligible);
        o.el.querySelector("[data-remaining-display]").textContent = fmt(
          o.remaining,
        );
      }
      if (c && cfg.requestType === "CELIAC") {
        o.el.querySelector("[data-requested-display]").textContent =
          c.requested_qty == null ? "—" : fmt(c.requested_qty);
        const d = o.el.querySelector("[data-denomination-display]");
        if (d)
          d.textContent =
            c.denomination == null
              ? "Denomination not configured"
              : `${c.denomination} per ${cfg.celiacSnapshot && c.item_category === 'BREAD' ? 'bread' : 'meal'}`;
      }
      if (data.original_availability?.[o.id] != null)
        availability.set(o.id, whole(data.original_availability[o.id]));
      if (availability.has(o.id))
        o.el.querySelector("[data-available-display]").textContent = fmt(
          availability.get(o.id),
        );
    }
    refreshSummary();
  }
  async function revalidate() {
    if (cfg.validationUrl) {
      const data = await api(cfg.validationUrl);
      applyContext(data);
    }
  }
  document.addEventListener("apex:warehouse-context-error", (e) =>
    applyContext(e.detail),
  );
  function fallbackEligible(l) {
    return (
      shortageFallback &&
      availability.has(l.id) &&
      availability.get(l.id) < byId(l.id).eligible
    );
  }
  function validateItem(item, allocations = item.allocations) {
    if (!item.item_id)
      throw Error("Choose a replacement Item, or remove its empty selection.");
    if (item.loading)
      throw Error(`Wait for ${item.item.item_name} stock to finish loading.`);
    if (item.error) throw Error(item.error);
    if (!allocations.length)
      throw Error(
        `${item.item.item_name}: select a batch, enter Quantity to Select, then click Add to Response.`,
      );
    const seen = new Set();
    for (const a of allocations) {
      if (!/^\d+$/.test(a.allocation_id) || seen.has(a.allocation_id))
        throw Error(
          "A valid Batch / Location source must be selected once per Item.",
        );
      seen.add(a.allocation_id);
      const n = number(a.quantity, `${sourceName(a)}: Quantity to Select`);
      const live = item.stock?.find((s) => s.allocation_id === a.allocation_id);
      if (!live)
        throw Error(
          `${sourceName(a)} is no longer eligible. Refresh stock and choose an available batch/location.`,
        );
      if (
        live.inventory_id == null ||
        live.location_id == null ||
        !/^[1-9]\d*$/.test(String(live.location_id))
      )
        throw Error(
          `${sourceName(a)}: choose a valid Warehouse / Location stock source.`,
        );
      if (n + reserved(a.allocation_id, item) > whole(live.available_qty))
        throw Error(
          `${sourceName(a)}: selected ${fmt(n)} exceeds available ${fmt(whole(live.available_qty) > reserved(a.allocation_id, item) ? whole(live.available_qty) - reserved(a.allocation_id, item) : 0n)} after the other draft selections.`,
        );
    }
    if (window.ApexStockQuantities.total(allocations) > MAX)
      throw Error(
        "The selected physical quantity exceeds the supported range.",
      );
  }
  function addToResponse(item) {
    const owner = ownerForItem(item);
    if (!owner || sent || busy) return;
    item.addMessage = "";
    item.addError = "";
    try {
      if (!item.picks.length) {
        item.addMessage = item.allocations.length
          ? "Selected stock is already in the response. Choose another batch or use Edit."
          : "Select an actual stock batch and enter its quantity first.";
        renderStockCard(item, stockElement(item));
        return;
      }
      const requested = byId(owner.rid),
        line = owner.line;
      if (owner.group) {
        for (const original of owner.group.originals) {
          const o = byId(original.request_line_id),
            l = lines.get(o.id);
          if (!l.selected || contextError(o))
            throw Error(contextError(o) || "Select the requested line first.");
          const coverage = number(
            original.qty_to_satisfy,
            "Group Quantity to Satisfy",
          );
          if (originalQty(l) + coverage > o.eligible)
            throw Error(
              `${o.item.item_name}: coverage exceeds the requested or remaining eligible quantity.`,
            );
        }
      } else {
        if (!line.selected || contextError(requested))
          throw Error(
            contextError(requested) || "Select this requested line first.",
          );
        if ((!line.mode && !groupFor(line.id)) || line.mode === "unable")
          throw Error(
            "Choose the authorized Original or Replacement stock method first.",
          );
        if (
          owner.kind === "replacement" &&
          !replacementAllowed &&
          !(line.fallback && fallbackEligible(line))
        )
          throw Error(
            "Replacement stock is not authorized for this requested line.",
          );
      }
      // Upsert canonical sources. Editing a prepared batch replaces its quantity;
      // an additional click never adds the same physical quantity a second time.
      const merged = new Map(
        item.allocations.map((a) => [a.allocation_id, clone(a)]),
      );
      for (const pick of item.picks)
        merged.set(pick.allocation_id, clone(pick));
      const next = [...merged.values()];
      validateItem(item, next);
      const nextQuantity = window.ApexStockQuantities.total(next);
      if (line) {
        let limit = requested.eligible;
        if ((replacementAllowed || line.fallback) && !groupFor(line.id)) {
          limit = number(line.satisfy, "Quantity to Satisfy");
          if (limit > requested.eligible)
            throw Error(
              `Quantity to Satisfy must not exceed ${fmt(requested.eligible)}.`,
            );
        }
        const group = groupFor(line.id);
        const groupCoverage = group
          ? whole(
              group.originals.find((row) => row.request_line_id === line.id)
                .qty_to_satisfy,
            )
          : 0n;
        if (owner.kind === "original" && nextQuantity + groupCoverage > limit)
          throw Error(
            "Added original stock would exceed the requested coverage or Remaining Eligible Quantity.",
          );
        if (owner.kind === "replacement" && limit <= originalQty(line))
          throw Error(
            "Quantity to Satisfy must include positive replacement coverage after the added original stock.",
          );
        if (privateRequest && owner.kind === "replacement") {
          const other = line.replacements
            .filter((i) => i !== item)
            .reduce((n, i) => n + quantity(i), 0n);
          if (other + nextQuantity > limit)
            throw Error(
              "Added replacement stock would exceed Quantity to Satisfy.",
            );
        }
      }
      item.allocations = next;
      item.picks = [];
      item.addMessage = `${item.item.item_name}: ${fmt(nextQuantity)} added to the prepared response. No Inventory movement was made.`;
      changed();
      renderStockCard(item, stockElement(item));
    } catch (error) {
      item.addError = error.message;
      renderStockCard(item, stockElement(item));
    }
    refreshSummary();
  }
  function editPrepared(item, allocationId) {
    const source = item.allocations.find(
      (a) => a.allocation_id === allocationId,
    );
    if (!source) return;
    item.picks = item.picks.filter((a) => a.allocation_id !== allocationId);
    item.picks.push(clone(source));
    item.warehouse = "";
    item.location = "";
    item.addMessage =
      "Change Quantity to Select, then click Add to Response to apply the edit.";
    item.addError = "";
    changed();
    renderStockCard(item, stockElement(item));
    stockElement(item)
      ?.querySelector(
        `[data-source-id="${allocationId}"] [data-batch-quantity]`,
      )
      ?.focus();
  }
  function removePrepared(item, allocationId) {
    item.allocations = item.allocations.filter(
      (a) => a.allocation_id !== allocationId,
    );
    item.picks = item.picks.filter((a) => a.allocation_id !== allocationId);
    item.addMessage = "Batch removed from the prepared response.";
    item.addError = "";
    changed();
    renderStockCard(item, stockElement(item));
    refreshSummary();
  }
  function issuesFor(o, complete = true) {
    const l = lines.get(o.id),
      messages = [];
    const add = (m) => {
      if (m && !messages.includes(m)) messages.push(m);
    };
    add(contextError(o));
    if (l.serverError) add(l.serverError);
    if (!l.selected) {
      if (complete)
        add(
          "Select this requested line and prepare stock or record Unable to Supply.",
        );
      return messages;
    }
    if (l.mode === "unable") {
      if (!l.reason.trim()) add("Enter an Unable to Supply reason.");
      if (l.reason.length > 2000)
        add("Unable to Supply reasons must be 2,000 characters or fewer.");
      return messages;
    }
    const g = groupFor(o.id);
    if (!l.mode && !g && !l.suggestions.length) {
      if (complete)
        add(
          "Choose Original Item Stock, Replacement Item Stock or Unable to Supply.",
        );
      return messages;
    }
    const original = originalQty(l),
      substitute = replacementCoverage(l),
      total = original + substitute;
    if (total > o.eligible)
      add(
        `Proposed coverage ${fmt(total)} exceeds Remaining Eligible Quantity / requested requirement ${fmt(o.eligible)}.`,
      );
    const items = lineItems(l).filter(
      (item) => item !== l.original || item.allocations.length,
    );
    if (complete && lineItems(l).some((item) => item.picks.length))
      add(
        "Click Add to Response to apply the selected stock, or clear the pending selection before Review.",
      );
    for (const item of items)
      try {
        validateItem(item);
      } catch (e) {
        add(e.message);
      }
    if (
      replacementAllowed &&
      !g &&
      l.mode !== "unable" &&
      !(l.suggestions.length && !original && !l.replacements.length)
    ) {
      try {
        const target = number(l.satisfy, "Quantity to Satisfy");
        if (target > o.eligible)
          add(`Quantity to Satisfy must not exceed ${fmt(o.eligible)}.`);
        if (l.mode === "original" && original !== target)
          add(
            "Selected original batch quantities must equal Quantity to Satisfy.",
          );
        if (["replacement", "mixed"].includes(l.mode) && target <= original)
          add(
            "Replacement coverage must be positive after original selected stock; adjust Quantity to Satisfy or use Original Item Stock.",
          );
        if (
          privateRequest &&
          ["replacement", "mixed"].includes(l.mode) &&
          l.replacements.reduce((n, i) => n + quantity(i), 0n) !== target
        )
          add(
            "Private / Cash replacement stock quantity must equal Quantity to Satisfy.",
          );
      } catch (e) {
        if (complete) add(e.message);
      }
    }
    if (!replacementAllowed && l.fallback) {
      if (!fallbackEligible(l))
        add(
          "The original Item no longer has a verified shortage; refresh stock before proposing a replacement.",
        );
      try {
        const target = number(l.satisfy, "Quantity to Satisfy");
        if (target > o.eligible || target <= original)
          add(
            "Alternative coverage must be positive and within the remaining eligible requirement.",
          );
      } catch (e) {
        if (complete) add(e.message);
      }
    }
    if (g) {
      try {
        const target = number(
          g.originals.find((r) => r.request_line_id === o.id).qty_to_satisfy,
          "Group replacement coverage",
        );
        if (original + target > o.eligible)
          add(
            "Original stock plus group coverage exceeds the eligible requirement.",
          );
        if (!g.items.length)
          add("Add at least one replacement Item to the shared group.");
        if (complete && g.items.some((item) => item.picks.length))
          add(
            "Apply the shared group's pending stock with Add to Response before Review.",
          );
        g.items.forEach((item) => validateItem(item));
      } catch (e) {
        add(e.message);
      }
    }
    if (!total && !l.suggestions.length && complete)
      add(
        "Select stock, propose an authorized alternative or record Unable to Supply.",
      );
    if (
      ["replacement", "mixed"].includes(l.mode) &&
      !g &&
      !l.replacements.length &&
      complete
    )
      add("Add a replacement Item and select its actual batches.");
    if (!replacementAllowed && l.suggestions.length) {
      add(
        "Original Only alternatives require actual eligible stock and batches. Remove this saved suggestion and use the explicit shortage replacement action; other requested lines are retained.",
      );
    }
    for (const s of l.suggestions) {
      if (!s.item_id)
        add(
          "Choose the suggested alternative Item or remove the empty suggestion.",
        );
      try {
        number(s.quantity, "Suggested quantity");
      } catch (e) {
        add(e.message);
      }
      if (s.remarks.length > 2000)
        add("Suggestion remarks must be 2,000 characters or fewer.");
      if (total >= o.requested)
        add(
          "Remove the suggestion because the requested line is already covered.",
        );
    }
    return messages;
  }
  function showLineErrors() {
    const errors = [];
    for (const o of originals) {
      const l = lines.get(o.id),
        m = issuesFor(o, showErrors),
        visible = showErrors
          ? m
          : [contextError(o), l.serverError].filter(Boolean);
      const cell = o.el.querySelector("[data-line-error]");
      cell.textContent = visible.join(" ");
      cell.hidden = !visible.length;
      o.el.classList.toggle("stock-line-invalid", visible.length > 0);
      o.el
        .querySelector("[data-requested-cell]")
        .classList.toggle("stock-requested-invalid", Boolean(contextError(o)));
      const section = document.querySelector(`[data-stock-line="${o.id}"]`);
      if (section) {
        section.classList.toggle("is-invalid", visible.length > 0);
        const e = section.querySelector("[data-stock-line-error]");
        e.textContent = visible.join(" ");
        e.hidden = !visible.length;
      }
      if (showErrors && m.length) errors.push({ o, m });
    }
    const box = $("stockLineErrors");
    box.hidden = !errors.length;
    if (errors.length)
      box.innerHTML = `<strong>${errors.length} requested item${errors.length === 1 ? "" : "s"} need attention.</strong><ul>${errors.map(({ o, m }) => `<li><a href="#stock-line-${esc(o.id)}" data-error-line="${esc(o.id)}">${esc(o.item.item_name)}: ${esc(m[0])}</a></li>`).join("")}</ul>`;
    else box.replaceChildren();
    return errors;
  }
  function refreshSummary() {
    const liveCoverage=refreshCoverage();
    let full = 0,
      partial = 0,
      replacements = 0,
      unable = 0;
    for (const o of originals) {
      const l = lines.get(o.id),
        n = covered(l),
        replacement = replacementCoverage(l);
      if (!replacement && n === o.requested && o.requested > 0n) full++;
      else if (n > 0n) partial++;
      if (replacement > 0n || l.suggestions.length) replacements++;
      if (l.mode === "unable" && l.reason.trim()) unable++;
      const checkbox = o.el.querySelector("[data-original-check]");
      checkbox.checked = l.selected;
      o.el.classList.toggle("stock-line-selected", l.selected);
      const summary = document.querySelector(
        `[data-stock-line="${o.id}"] [data-live-summary]`,
      );
      if (summary) {
        const lineCoverage=liveCoverage?.lines.find(row => row.request_line_id===o.id);
        const coverageText=lineCoverage?.percent != null ? `${lineCoverage.percent}%` : lineCoverage?.state==='invalid' ? 'Check quantities' : lineCoverage?.state==='indeterminate' ? 'Equivalence not defined' : 'Quantity required';
        summary.innerHTML = `<span>Requested: <strong>${fmt(o.requested)}</strong></span><span>Original added: <strong>${fmt(originalQty(l))}</strong></span><span>Added to Response: <strong>${fmt(n)}</strong></span>${replacement ? `<span>Replacement requirement proposed: <strong>${fmt(replacement)}</strong></span>` : ""}<span>Live coverage: <strong class="stock-coverage-value">${esc(coverageText)}</strong></span><span class="${n < o.requested ? "stock-shortage" : ""}">Uncovered requirement: <strong>${fmt(o.requested > n ? o.requested - n : 0n)} ${esc(o.uom)}</strong></span>`;
      }
      const badge = document.querySelector(
        `[data-stock-line="${o.id}"] [data-line-status]`,
      );
      if (badge)
        badge.textContent =
          l.mode === "unable"
            ? "Unable to Supply"
            : replacement > 0n
              ? "Replacement proposed"
              : n > o.requested
                ? "Check quantities"
                : n === o.requested && o.requested > 0n
                  ? "Fully covered"
                  : n > 0n ? "Partially covered" : "Not prepared";
    }
    $("selectedLineCount").textContent =
      `${selected().length} of ${originals.length} selected`;
    $("selectAllRequested").checked =
      originals.length > 0 && selected().length === originals.length;
    $("selectAllRequested").indeterminate =
      selected().length > 0 && selected().length < originals.length;
    const errors = showLineErrors();
    const summary = [
      ["Requested lines", originals.length],
      ["Fully covered", full],
      ["Partially covered", partial],
      ["Replacement lines", replacements],
      ["Unable to Supply", unable],
      [
        "Invalid / incomplete",
        originals.filter((o) => issuesFor(o).length).length,
      ],
    ];
    $("stockRequestTotals").innerHTML = summary
      .map(([label, n]) => `<span>${label}: <strong>${n}</strong></span>`)
      .join("");
    $("stockRequestTotals").hidden = stage === 1 || stage === 3;
    $("offerSummary").textContent =
      stage === 1
        ? `${selected().length} requested lines selected.`
        : stage === 2
          ? `${full + partial + unable} of ${originals.length} lines prepared. No Inventory movement has been made.`
          : reviewed
            ? "Review complete. Send saves the Warehouse proposal."
            : "Checking response before Send…";
    refreshAvailability();
    renderPreparedSummary();
    return errors;
  }
  function renderLine(o) {
    const l = lines.get(o.id),
      g = groupFor(o.id);
    let section = document.querySelector(`[data-stock-line="${o.id}"]`);
    if (!section) {
      section = document.createElement("details");
      section.className = "stock-line-section";
      section.dataset.stockLine = o.id;
      section.id = `stock-line-${o.id}`;
      $("stockPreparationLines").append(section);
    }
    section.open = l.open !== false;
    section.ontoggle = () => {
      l.open = section.open;
      scheduleDraft();
    };
    const modes = replacementAllowed
      ? [
          ["original", "Original Item Stock"],
          ["replacement", "Replacement Item Stock"],
          ...(!privateRequest
            ? [["mixed", "Original + Replacement Stock"]]
            : []),
          ["unable", "Unable to Supply"],
        ]
      : [
          ["original", "Original Item Stock"],
          ["unable", "Unable to Supply"],
        ];
    section.innerHTML = `<summary><div><h3>${esc(o.item.item_name)}</h3><small>${esc(o.item.item_code)} · NUPCO ${esc(o.item.nupco_code || "—")} · PO: ${esc(o.po || "—")} · Line: ${esc(o.line || "—")}</small></div><div class="stock-line-summary">Requested <strong>${fmt(o.requested)} ${esc(o.uom)}</strong> · Remaining Eligible <strong>${fmt(o.remaining)}</strong><br>Available Stock <strong data-line-available>${availability.has(o.id) ? fmt(availability.get(o.id)) : "—"}</strong> · <span data-line-status>Not prepared</span></div></summary><div class="stock-line-body"><p class="stock-inline-error" data-stock-line-error role="alert" hidden></p>${g ? `<p class="stock-guidance">Replacement coverage for this line is in <a href="#stock-group-${esc(g.uid)}">Shared Group ${esc(g.label)}</a>. Original batches may be selected here for any remaining original coverage.</p>` : `<fieldset class="stock-fulfillment-choice"><legend>Fulfillment for this requested line</legend>${modes.map(([value, label]) => `<label><input type="radio" name="stock_mode_${esc(o.id)}" data-fulfillment-mode value="${value}" ${l.mode === value ? "checked" : ""}>${label}</label>`).join("")}</fieldset>`}<div data-line-target></div><div data-original-card></div><div data-replacement-cards></div><div data-line-actions></div><div data-suggestion-cards></div><div data-unable-panel ${l.mode === "unable" ? "" : "hidden"}><label class="stock-field"><span>Unable to Supply reason</span><textarea rows="2" maxlength="2000" data-unable-reason aria-label="Unable to Supply reason for ${esc(o.item.item_name)}">${esc(l.reason)}</textarea></label></div><div data-live-summary class="stock-live-summary" aria-live="polite"></div><label class="stock-field stock-line-remark"><span>Item comments / remarks</span><textarea data-line-comment rows="1" maxlength="1000" aria-label="Comments for ${esc(o.item.item_name)}">${esc(l.comment)}</textarea></label><div class="stock-card-actions"><button type="button" class="btn btn-ghost btn-small" data-clear-line>Clear This Line’s Stock Selections</button></div></div>`;
    section.querySelectorAll("[data-fulfillment-mode]").forEach(
      (input) =>
        (input.onchange = () => {
          const next = input.value,
            hasOriginal =
              l.original.allocations.length || l.original.picks.length,
            hasReplacement = l.replacements.some(
              (i) => i.allocations.length || i.picks.length || i.item_id,
            );
          if (
            (next === "original" && hasReplacement) ||
            (next === "replacement" && hasOriginal) ||
            (next === "unable" &&
              (hasOriginal || hasReplacement || l.suggestions.length))
          ) {
            input.checked = false;
            const previous = section.querySelector(
              `[data-fulfillment-mode][value="${l.mode}"]`,
            );
            if (previous) previous.checked = true;
            lineFail(
              l.id,
              "Remove the existing stock selections before changing this supply method, or choose Original + Replacement Stock where permitted. Clear This Line’s Stock Selections keeps other lines unchanged.",
            );
            return;
          }
          l.mode = next;
          l.fallback = false;
          if (next === "replacement" && !l.replacements.length)
            l.replacements.push(newItem());
          changed();
          renderLine(o);
          loadLineStocks(l);
        }),
    );
    section.querySelector("[data-unable-reason]").oninput = (e) => {
      l.reason = e.target.value;
      changed();
    };
    section.querySelector("[data-line-comment]").oninput = (e) => {
      l.comment = e.target.value;
      changed();
    };
    section.querySelector("[data-clear-line]").onclick = () => {
      if (g) {
        lineFail(
          l.id,
          "Remove this line’s shared group before clearing its original selections. Other requested lines are retained.",
        );
        return;
      }
      l.original.allocations = [];
      l.original.picks = [];
      l.replacements = [];
      l.suggestions = [];
      l.satisfy = "";
      l.reason = "";
      l.fallback = false;
      l.mode = replacementAllowed ? "" : "original";
      changed();
      renderLine(o);
      loadLineStocks(l);
    };
    const target = section.querySelector("[data-line-target]");
    if (
      !g &&
      l.mode !== "unable" &&
      (replacementAllowed || l.fallback) &&
      l.mode
    ) {
      target.innerHTML = `<label class="stock-field stock-target"><span>Quantity to Satisfy</span><input type="text" inputmode="numeric" pattern="[0-9]*" data-satisfy value="${esc(l.satisfy)}" aria-label="Quantity to Satisfy for ${esc(o.item.item_name)}" placeholder="Enter quantity"><small>Proposed coverage of the original requested line; maximum ${fmt(o.eligible)} ${esc(o.uom)}.${l.mode === "mixed" || l.mode === "replacement" ? " Replacement physical units are recorded separately; customer approval confirms the proposed coverage." : ""}</small></label>`;
      target.querySelector("[data-satisfy]").oninput = (e) => {
        l.satisfy = e.target.value;
        changed();
      };
    }
    if (isOriginal(l) && l.mode !== "unable") {
      const card = document.createElement("div");
      section.querySelector("[data-original-card]").append(card);
      renderStockCard(l.original, card);
    }
    renderReplacementCards(
      l,
      section.querySelector("[data-replacement-cards]"),
    );
    const actions = section.querySelector("[data-line-actions]");
    if (!g && ["replacement", "mixed"].includes(l.mode)) {
      const add = document.createElement("button");
      add.type = "button";
      add.className = "btn btn-secondary btn-small";
      add.dataset.addReplacement = "";
      add.textContent = l.replacements.length
        ? "Add Another Replacement Item"
        : "Add Replacement Item";
      add.onclick = () => {
        const item = newItem();
        l.replacements.push(item);
        changed();
        renderLine(o);
        document
          .querySelector(`[data-stock-item="${item.uid}"] [data-search-query]`)
          ?.focus();
      };
      actions.append(add);
    }
    if (!g && l.mode !== "unable" && fallbackEligible(l) && !l.fallback) {
      const fallback = document.createElement("button");
      fallback.type = "button";
      fallback.className = "btn btn-secondary btn-small";
      fallback.dataset.shortageReplacement = "";
      fallback.textContent = "Propose Replacement for Original Stock Shortage";
      fallback.onclick = () => {
        l.fallback = true;
        l.mode = quantity(l.original) > 0n ? "mixed" : "replacement";
        l.replacements.push(newItem());
        changed();
        renderLine(o);
      };
      actions.append(fallback);
    }
    if (!privateRequest && l.mode !== "unable" && replacementAllowed && !g) {
      const suggestion = document.createElement("button");
      suggestion.type = "button";
      suggestion.className = "btn btn-ghost btn-small";
      suggestion.dataset.addSuggestion = "";
      suggestion.textContent = "Suggest an Alternative Without Stock";
      suggestion.onclick = () => {
        l.suggestions.push({
          uid: `suggestion-${++serial}`,
          item_id: "",
          item: {},
          quantity: "",
          remarks: "",
          query: "",
          page: 1,
        });
        changed();
        renderLine(o);
      };
      actions.append(suggestion);
    }
    renderSuggestions(l, section.querySelector("[data-suggestion-cards]"));
    refreshSummary();
  }
  function renderReplacementCards(l, host) {
    host.replaceChildren();
    if (groupFor(l.id) || !["replacement", "mixed"].includes(l.mode)) return;
    for (const item of l.replacements) {
      const card = document.createElement("div");
      host.append(card);
      renderStockCard(item, card);
    }
    if (!l.replacements.length)
      host.innerHTML =
        '<p class="stock-empty">Add a replacement Item, then select its actual eligible stock.</p>';
  }
  function renderSuggestions(l, host) {
    host.replaceChildren();
    for (const s of l.suggestions) {
      const card = document.createElement("section");
      card.className = "stock-item-card";
      card.dataset.suggestion = s.uid;
      card.innerHTML = `<div class="stock-card-heading"><div><span class="stock-kind is-replacement">Suggested alternative · No stock allocated</span><h4>${esc(s.item?.item_name || "Choose Suggested Item")}</h4></div><button type="button" class="btn btn-ghost btn-small" data-remove-suggestion>Remove Suggestion</button></div><div data-suggestion-search></div><div class="stock-source-filters"><label class="stock-field"><span>Suggested Quantity</span><input type="text" inputmode="numeric" pattern="[0-9]*" data-suggestion-quantity value="${esc(s.quantity)}"></label><label class="stock-field"><span>Remarks</span><input data-suggestion-remarks maxlength="2000" value="${esc(s.remarks)}"></label></div><small class="stock-guidance">This suggestion has no batch allocation and does not count as fulfilled coverage. Stock must be selected and revalidated before Booking.</small>`;
      host.append(card);
      renderSearch(card.querySelector("[data-suggestion-search]"), {
        rid: l.id,
        suggestion: true,
        query: s.query,
        page: s.page,
        exclude: new Set([
          byId(l.id).item_id,
          ...l.suggestions.filter((a) => a !== s).map((a) => a.item_id),
        ]),
        onChoose: (item) => {
          s.item_id = String(item.item_id ?? item.id);
          s.item = {
            item_name: item.item_name,
            item_code: item.item_code,
            nupco_code: item.nupco_code,
          };
          changed();
          renderSuggestions(l, host);
        },
      });
      card.querySelector("[data-suggestion-quantity]").oninput = (e) => {
        s.quantity = e.target.value;
        changed();
      };
      card.querySelector("[data-suggestion-remarks]").oninput = (e) => {
        s.remarks = e.target.value;
        changed();
      };
      card.querySelector("[data-remove-suggestion]").onclick = () => {
        l.suggestions = l.suggestions.filter((x) => x !== s);
        changed();
        renderSuggestions(l, host);
      };
    }
  }
  function renderSearch(host, options) {
    const token = uuid();
    host.dataset.searchToken = token;
    host.innerHTML = `<div class="stock-search"><form class="stock-search-form" data-replacement-search><input type="search" data-search-query value="${esc(options.query || "")}" placeholder="Item code, NUPCO or name" aria-label="Search replacement Items" autocomplete="off"><button type="submit" class="btn btn-secondary btn-small">Search</button></form><p class="stock-search-status" data-search-status role="status">Enter at least two characters, then press Enter.</p><div class="stock-search-results" data-search-results hidden></div><div class="stock-search-paging" data-search-paging hidden><button type="button" class="btn btn-ghost btn-small" data-search-prev>Previous</button><span data-search-page></span><button type="button" class="btn btn-ghost btn-small" data-search-next>Next</button></div></div>`;
    let page = options.page || 1,
      sequence = 0,
      controller = null;
    const query = host.querySelector("[data-search-query]"),
      status = host.querySelector("[data-search-status]"),
      results = host.querySelector("[data-search-results]");
    const search = async () => {
      const q = query.value.trim();
      if (q.length < 2) {
        status.textContent = "Enter at least two characters, then press Enter.";
        return;
      }
      controller?.abort();
      controller = new AbortController();
      const version = ++sequence;
      status.textContent = "Loading eligible replacement Items…";
      const url = new URL(cfg.itemUrl, location.origin);
      url.searchParams.set("request_line_id", options.rid);
      url.searchParams.set("q", q);
      url.searchParams.set("page", String(page));
      if (options.suggestion) url.searchParams.set("suggestion", "1");
      try {
        const data = await api(url, { signal: controller.signal });
        if (
          !host.isConnected ||
          version !== sequence ||
          host.dataset.searchToken !== token
        )
          return;
        results.replaceChildren();
        results.hidden = false;
        for (const item of data.results || []) {
          const id = String(item.item_id ?? item.id);
          if (options.exclude?.has(id)) continue;
          const button = document.createElement("button");
          button.type = "button";
          button.dataset.pickItem = id;
          button.innerHTML = `<span><strong>${esc(item.item_name)}</strong><small>${esc(item.item_code)} · NUPCO ${esc(item.nupco_code || "—")}</small></span><span>${item.available_qty == null ? "Rechecked when selected" : `${fmt(item.available_qty)} available`}</span>`;
          button.onclick = () => {
            sequence++;
            controller?.abort();
            options.onChoose(item);
          };
          results.append(button);
        }
        status.textContent = results.children.length
          ? "Choose the replacement Item below."
          : "No eligible matching Item was found.";
        host.querySelector("[data-search-paging]").hidden =
          !data.has_prev && !data.has_next;
        host.querySelector("[data-search-prev]").disabled = !data.has_prev;
        host.querySelector("[data-search-next]").disabled = !data.has_next;
        host.querySelector("[data-search-page]").textContent =
          `Page ${data.page || page}${data.pages ? ` of ${data.pages}` : ""}`;
      } catch (e) {
        if (e.name !== "AbortError" && host.isConnected && version === sequence)
          status.textContent = e.message;
      }
    };
    host.querySelector("form").onsubmit = (e) => {
      e.preventDefault();
      page = 1;
      search();
    };
    query.oninput = () => {
      sequence++;
      controller?.abort();
      results.hidden = true;
      host.querySelector("[data-search-paging]").hidden = true;
      status.textContent = "Press Enter to load matching Items.";
      options.onQuery?.(query.value);
    };
    host.querySelector("[data-search-prev]").onclick = () => {
      if (page > 1) {
        page--;
        search();
      }
    };
    host.querySelector("[data-search-next]").onclick = () => {
      page++;
      search();
    };
  }
  function renderStockCard(item, host) {
    const owner = ownerForItem(item);
    if (!owner) return;
    host.className = "stock-item-card";
    host.dataset.stockItem = item.uid;
    host.innerHTML = `<div class="stock-card-heading"><div><span class="stock-kind ${owner.kind === "replacement" ? "is-replacement" : ""}">${owner.kind === "original" ? "Original Item Stock" : "Replacement Item Stock"}</span><h4>${esc(item.item.item_name || "Choose Replacement Item")}</h4><small>${esc(item.item.item_code)}${item.item.nupco_code ? ` · NUPCO ${esc(item.item.nupco_code)}` : ""}</small></div><div class="stock-card-actions">${owner.kind === "replacement" ? '<button type="button" class="btn btn-ghost btn-small" data-remove-replacement>Remove Replacement Item</button>' : ""}${item.item_id ? '<button type="button" class="btn btn-ghost btn-small" data-refresh-stock>Refresh Stock</button>' : ""}</div></div><div data-stock-search></div><p data-stock-loading class="stock-search-status" role="status">${esc(item.loading ? "Loading eligible stock…" : item.error || "")}</p><div data-stock-sources></div><div class="stock-add-controls"><span>Selected to add: <strong data-picked-total>${fmt(pickedQuantity(item))}</strong></span><button type="button" class="btn btn-primary btn-small" data-add-to-response ${item.loading || !item.item_id ? "disabled" : ""}>Add to Response</button><button type="button" class="btn btn-ghost btn-small" data-clear-picks ${item.picks.length ? "" : "disabled"}>Clear Selection</button></div><p data-add-feedback class="${item.addError ? "stock-inline-error" : "stock-add-feedback"}" role="status" ${item.addError || item.addMessage ? "" : "hidden"}>${esc(item.addError || item.addMessage)}</p><div class="stock-item-total"><span>Added to Response${owner.kind === "replacement" ? " · replacement physical quantity" : ""}</span><strong data-item-total>${fmt(quantity(item))}</strong></div><div data-added-stock></div>`;
    host.querySelector("[data-add-to-response]").onclick = () =>
      addToResponse(item);
    host.querySelector("[data-clear-picks]").onclick = () => {
      item.picks = [];
      item.addMessage =
        "Pending selection cleared. Added response entries are unchanged.";
      item.addError = "";
      changed();
      renderStockCard(item, host);
    };
    renderPreparedEntries(item, host.querySelector("[data-added-stock]"));
    const remove = host.querySelector("[data-remove-replacement]");
    if (remove)
      remove.onclick = () => {
        item.stockSeq++;
        if (owner.group) {
          owner.group.items = owner.group.items.filter((i) => i !== item);
          changed();
          renderGroup(owner.group);
        } else {
          owner.line.replacements = owner.line.replacements.filter(
            (i) => i !== item,
          );
          changed();
          renderLine(byId(owner.rid));
        }
      };
    const refresh = host.querySelector("[data-refresh-stock]");
    if (refresh) {
      refresh.disabled = item.loading;
      refresh.onclick = () => loadStock(item, true);
    }
    if (!item.item_id) {
      const excluded = new Set(
        owner.group
          ? owner.group.originals.map((r) => byId(r.request_line_id).item_id)
          : [byId(owner.rid).item_id],
      );
      (owner.group?.items || owner.line?.replacements || [])
        .filter((i) => i !== item)
        .forEach((i) => excluded.add(i.item_id));
      renderSearch(host.querySelector("[data-stock-search]"), {
        rid: owner.rid,
        suggestion: owner.fallback,
        query: item.query,
        page: item.page,
        exclude: excluded,
        onQuery: (q) => {
          item.query = q;
          scheduleDraft();
        },
        onChoose: (row) => {
          item.item_id = String(row.item_id ?? row.id);
          item.item = {
            item_name: row.item_name,
            item_code: row.item_code,
            nupco_code: row.nupco_code,
          };
          item.stock = null;
          item.allocations = [];
          item.picks = [];
          changed();
          renderStockCard(item, host);
          loadStock(item);
        },
      });
    } else renderSources(item, host.querySelector("[data-stock-sources]"));
  }
  function stockElement(item) {
    return document.querySelector(`[data-stock-item="${item.uid}"]`);
  }
  function sourceRows(item) {
    const live = item.stock || [],
      missing = [
        ...new Map(
          [...item.allocations, ...item.picks].map((a) => [a.allocation_id, a]),
        ).values(),
      ]
        .filter((a) => !live.some((s) => s.allocation_id === a.allocation_id))
        .map((a) => ({ ...a, missing: true, available_qty: "0" }));
    return [...live, ...missing];
  }
  function renderSources(item, host) {
    if (!item.stock) {
      host.innerHTML = `<p class="stock-empty">${item.loading ? "Loading eligible stock…" : item.error ? "Stock lookup failed. Your saved selections are retained; use Refresh Stock." : "Refresh Stock to load actual eligible batches and locations."}</p>`;
      return;
    }
    const sources = sourceRows(item);
    // Unavailable saved sources stay visible for correction, but are never
    // offered as new selectable Warehouse/Location filter choices.
    const eligibleSources = item.stock.filter(
      (source) => whole(source.available_qty) > 0n,
    );
    const warehouses = [
      ...new Set(
        eligibleSources
          .map((s) => s.warehouse_code || s.main_location || "")
          .filter(Boolean),
      ),
    ];
    if (item.warehouse && !warehouses.includes(item.warehouse))
      item.warehouse = "";
    const locations = new Map(
      eligibleSources
        .filter(
          (s) =>
            /^[1-9]\d*$/.test(String(s.location_id)) &&
            (!item.warehouse ||
              (s.warehouse_code || s.main_location || "") === item.warehouse),
        )
        .map((s) => [
          String(s.location_id),
          s.location ||
            s.location_name ||
            s.main_location ||
            "Warehouse location",
        ]),
    );
    if (item.warehouse && !warehouses.includes(item.warehouse))
      item.warehouse = "";
    if (item.location && !locations.has(item.location)) item.location = "";
    host.innerHTML = `<div class="stock-source-filters"><label class="stock-field"><span>Warehouse</span><select data-warehouse-filter aria-label="Warehouse for ${esc(item.item.item_name)}"><option value="">All eligible Warehouses</option>${warehouses.map((w) => `<option value="${esc(w)}" ${w === item.warehouse ? "selected" : ""}>${esc(w)}</option>`).join("")}</select></label><label class="stock-field"><span>Storage Location</span><select data-location-filter aria-label="Location for ${esc(item.item.item_name)}"><option value="">All eligible Locations</option>${[...locations].map(([id, label]) => `<option value="${esc(id)}" ${id === item.location ? "selected" : ""}>${esc(label)}</option>`).join("")}</select></label><small>Availability accounts for other selections in this response. Dates and locations come from Inventory.</small></div><div class="stock-batch-wrap" tabindex="0" aria-label="${esc(item.item.item_name)} available batches; scroll horizontally"><table class="erp-table compact-table stock-batch-table" data-no-auto-pagination="true" data-layout-key="delivery_requests.stock_batch_selection" data-layout-defaults="source" data-layout-module="Delivery Requests" data-layout-label="Warehouse Response · Available Stock Batches" data-layout-permissions="warehouse_delivery_requests" data-layout-workspaces="healthcare" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;delivery_requests/_stock_response_workflow.html&quot;,&quot;blueprint&quot;:&quot;delivery_requests&quot;,&quot;endpoint&quot;:&quot;delivery_requests.edit_stock_response&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#stockPreparationLines&quot;,&quot;templates&quot;:[&quot;delivery_requests/group_offer.html&quot;],&quot;row_template&quot;:&quot;delivery_requests.stock_batch_selection&quot;}" data-layout-access-rules="[[&quot;warehouse_delivery_requests&quot;,&quot;edit&quot;]]"><colgroup><col><col><col><col><col><col><col><col></colgroup><thead><tr><th class="select-cell" data-layout-column="select" data-layout-label="Select" data-layout-required="true" data-layout-fixed="true">Select</th><th data-layout-column="warehouse" data-layout-label="Warehouse" data-layout-required="true" data-layout-fixed="true">Warehouse</th><th data-layout-column="location" data-layout-label="Location" data-layout-required="true" data-layout-fixed="true">Location</th><th data-layout-column="batch_number" data-layout-label="Batch Number" data-layout-required="true" data-layout-fixed="true">Batch Number</th><th data-layout-column="mfg" data-layout-label="MFG" data-layout-required="true" data-layout-fixed="true">MFG</th><th data-layout-column="exp" data-layout-label="EXP" data-layout-required="true" data-layout-fixed="true">EXP</th><th class="quantity-head" data-layout-column="available_qty" data-layout-label="Available Quantity" data-layout-required="true" data-layout-fixed="true">Available Quantity</th><th class="quantity-head" data-layout-column="qty_to_select" data-layout-label="Quantity to Select" data-layout-required="true" data-layout-fixed="true">Quantity to Select</th></tr></thead><tbody></tbody></table></div>`;
    host.querySelector("[data-warehouse-filter]").onchange = (e) => {
      item.warehouse = e.target.value;
      item.location = "";
      renderSources(item, host);
      scheduleDraft();
    };
    host.querySelector("[data-location-filter]").onchange = (e) => {
      item.location = e.target.value;
      renderSources(item, host);
      scheduleDraft();
    };
    const tbody = host.querySelector("tbody");
    let visible = 0;
    for (const source of sources) {
      if (
        item.warehouse &&
        (source.warehouse_code || source.main_location || "") !== item.warehouse
      )
        continue;
      if (item.location && String(source.location_id) !== item.location)
        continue;
      visible++;
      const chosen = item.picks.find(
          (a) => a.allocation_id === source.allocation_id,
        ),
        prepared = item.allocations.find(
          (a) => a.allocation_id === source.allocation_id,
        ),
        remaining =
          whole(source.available_qty) -
          reserved(source.allocation_id, item) -
          (chosen ? 0n : whole(prepared?.quantity)),
        row = document.createElement("tr");
      row.dataset.sourceId = source.allocation_id;
      row.classList.toggle("stock-batch-row-selected", Boolean(chosen));
      /* apex-table-row: delivery_requests.stock_batch_selection */ row.innerHTML = `<td class="select-cell"><input type="checkbox" data-batch-select aria-label="Select ${esc(sourceName(source))} for ${esc(item.item.item_name)}" ${chosen ? "checked" : ""} ${(source.missing || remaining <= 0n || prepared) && !chosen ? "disabled" : ""}></td><td>${esc(source.warehouse_code || source.main_location || "—")}</td><td>${esc(source.location || source.location_name || source.main_location || "Warehouse location")}${source.missing ? '<small class="stock-inline-error">Location / batch no longer eligible</small>' : ""}</td><td>${esc(source.batch || source.batch_number || "—")}${prepared ? "<small>Added to response · use Edit below</small>" : ""}</td><td>${esc(source.mfg_date || source.manufacture_date || "—")}</td><td>${esc(source.expiry || source.exp_date || "—")}</td><td class="quantity-cell" data-batch-available>${fmt(remaining > 0n ? remaining : 0n)}</td><td class="quantity-cell"><input type="text" inputmode="numeric" pattern="[0-9]*" data-batch-quantity aria-label="Quantity to Select ${esc(sourceName(source))} for ${esc(item.item.item_name)}" placeholder="Quantity" value="${esc(chosen?.quantity || "")}" ${chosen ? "" : "disabled"}></td>`;
      row.querySelector("[data-batch-select]").onchange = (e) => {
        if (e.target.checked) {
          if (!item.picks.some((a) => a.allocation_id === source.allocation_id))
            item.picks.push({ ...source, quantity: "" });
          row.querySelector("[data-batch-quantity]").disabled = false;
          row.querySelector("[data-batch-quantity]").focus();
        } else {
          item.picks = item.picks.filter(
            (a) => a.allocation_id !== source.allocation_id,
          );
          row.querySelector("[data-batch-quantity]").value = "";
          row.querySelector("[data-batch-quantity]").disabled = true;
        }
        row.classList.toggle("stock-batch-row-selected", e.target.checked);
        item.addMessage = "";
        item.addError = "";
        changed();
      };
      row.querySelector("[data-batch-quantity]").oninput = (e) => {
        const a = item.picks.find(
          (a) => a.allocation_id === source.allocation_id,
        );
        if (a) {
          a.quantity = e.target.value.trim();
          item.addMessage = "";
          item.addError = "";
          changed();
        }
      };
      tbody.append(row);
    }
    if (!visible)
      tbody.innerHTML =
        '<tr><td colspan="8" class="stock-empty">No eligible stock is available for the selected Warehouse / Location. Refresh stock, change the filter or record the shortage.</td></tr>';
    refreshAvailability();
  }
  function refreshAvailability() {
    for (const item of allItems()) {
      const host = stockElement(item);
      if (!host) continue;
      const total = host.querySelector("[data-item-total]");
      if (total) total.textContent = fmt(quantity(item));
      const picked = host.querySelector("[data-picked-total]");
      if (picked) picked.textContent = fmt(pickedQuantity(item));
      const clear = host.querySelector("[data-clear-picks]");
      if (clear) clear.disabled = !item.picks.length;
      const feedback = host.querySelector("[data-add-feedback]");
      if (feedback) {
        feedback.textContent = item.addError || item.addMessage;
        feedback.hidden = !(item.addError || item.addMessage);
        feedback.className = item.addError
          ? "stock-inline-error"
          : "stock-add-feedback";
      }
      for (const row of host.querySelectorAll("[data-source-id]")) {
        const aid = row.dataset.sourceId,
          source = item.stock?.find((a) => a.allocation_id === aid),
          chosen = item.picks.find((a) => a.allocation_id === aid),
          prepared = item.allocations.find((a) => a.allocation_id === aid),
          other = reserved(aid, item),
          remaining = source
            ? whole(source.available_qty) -
              other -
              (chosen ? 0n : whole(prepared?.quantity))
            : 0n;
        row.querySelector("[data-batch-available]").textContent = fmt(
          remaining > 0n ? remaining : 0n,
        );
        const checkbox = row.querySelector("[data-batch-select]");
        checkbox.disabled =
          !chosen && (!source || remaining <= 0n || Boolean(prepared));
        const input = row.querySelector("[data-batch-quantity]");
        let invalid = false;
        if (chosen) {
          try {
            const n = number(chosen.quantity);
            invalid = !source || n > remaining;
          } catch (_) {
            invalid = Boolean(chosen.quantity) || showErrors;
          }
        }
        input.setAttribute("aria-invalid", String(invalid));
      }
    }
  }
  async function loadStock(item, force = false) {
    if (!item?.item_id) return;
    if (item.loading && !force) return;
    const owner = ownerForItem(item);
    if (!owner) return;
    const sequence = ++item.stockSeq;
    item.loading = true;
    item.error = "";
    const host = stockElement(item);
    if (host) renderStockCard(item, host);
    const url = new URL(cfg.stockUrl, location.origin);
    url.searchParams.set("request_line_id", owner.rid);
    url.searchParams.set("item_id", item.item_id);
    if (owner.fallback) url.searchParams.set("original_only_proposal", "1");
    try {
      const data = await api(url);
      if (sequence !== item.stockSeq || !ownerForItem(item)) return;
      item.stock = (data.results || []).map((s) => ({
        ...s,
        allocation_id: String(s.allocation_id),
        inventory_id: s.inventory_id == null ? null : String(s.inventory_id),
        location_id: s.location_id == null ? null : String(s.location_id),
        item_id: s.item_id == null ? item.item_id : String(s.item_id),
        available_qty: String(s.available_qty ?? "0"),
      }));
      if (item.legacyPendingInputs) {
        for (const [aid, value] of Object.entries(item.legacyPendingInputs)) {
          const live = item.stock.find((s) => s.allocation_id === aid);
          if (
            live &&
            String(value).trim() &&
            !item.picks.some((a) => a.allocation_id === aid)
          )
            item.picks.push({ ...live, quantity: String(value) });
        }
        delete item.legacyPendingInputs;
      }
      for (const a of [...item.allocations, ...item.picks]) {
        const live = item.stock.find(
          (s) => s.allocation_id === a.allocation_id,
        );
        if (live) {
          const n = a.quantity;
          Object.assign(a, live, { quantity: n });
        }
      }
      if (owner.kind === "original") {
        availability.set(
          owner.rid,
          item.stock.reduce((n, s) => n + whole(s.available_qty), 0n),
        );
        const summary = document.querySelector(
          `[data-stock-line="${owner.rid}"] [data-line-available]`,
        );
        if (summary) summary.textContent = fmt(availability.get(owner.rid));
        byId(owner.rid).el.querySelector(
          "[data-available-display]",
        ).textContent = fmt(availability.get(owner.rid));
      }
    } catch (e) {
      if (sequence === item.stockSeq) item.error = e.message;
    } finally {
      if (sequence === item.stockSeq) {
        item.loading = false;
        const current = stockElement(item);
        if (current) renderStockCard(item, current);
        refreshSummary();
        scheduleDraft();
      }
    }
  }
  async function loadLineStocks(l, force = false) {
    const items = lineItems(l).filter((i) => i.item_id);
    await Promise.all(
      items.filter((i) => force || !i.stock).map((i) => loadStock(i, force)),
    );
    if (fallbackEligible(l) && !l.fallback && isOriginal(l) && stage === 2)
      renderLine(byId(l.id));
  }
  function renderGroupBuilder() {
    const host = $("groupCandidates");
    host.replaceChildren();
    for (const o of selected()) {
      const l = lines.get(o.id),
        taken = Boolean(
          groupFor(o.id) ||
            l.replacements.length ||
            l.suggestions.length ||
            l.mode === "unable",
        );
      const row = document.createElement("div");
      row.className = "stock-group-candidate";
      row.dataset.groupCandidate = o.id;
      row.innerHTML = `<label class="stock-check-label"><input type="checkbox" data-group-member ${taken ? "disabled" : ""}><span><strong>${esc(o.item.item_name)}</strong><small> · PO ${esc(o.po)} / ${esc(o.line)} · Uncovered eligible ${fmt(o.eligible > originalQty(l) ? o.eligible - originalQty(l) : 0n)}${taken ? " · Already prepared separately or grouped" : ""}</small></span></label><input type="text" inputmode="numeric" pattern="[0-9]*" data-group-satisfy aria-label="Group Quantity to Satisfy for ${esc(o.item.item_name)}" placeholder="Coverage quantity" disabled>`;
      row.querySelector("[data-group-member]").onchange = (e) => {
        row.querySelector("[data-group-satisfy]").disabled = !e.target.checked;
        if (e.target.checked) row.querySelector("[data-group-satisfy]").focus();
      };
      host.append(row);
    }
  }
  function renderGroup(g) {
    let host = document.querySelector(`[data-stock-group="${g.uid}"]`);
    if (!host) {
      host = document.createElement("section");
      host.className = "stock-line-section";
      host.dataset.stockGroup = g.uid;
      host.id = `stock-group-${g.uid}`;
      $("stockPreparationGroups").append(host);
    }
    host.innerHTML = `<div class="stock-line-body"><div class="stock-card-heading"><div><h3>Shared Replacement Group ${esc(g.label)}</h3><p class="stock-guidance">Stock is selected once for this basket. The requested coverage below remains linked to each original PO line.</p></div><button type="button" class="btn btn-ghost btn-small" data-remove-group>Remove Group</button></div><div data-group-coverage>${g.originals.map((r) => `<label class="stock-group-candidate"><span><strong>${esc(byId(r.request_line_id).item.item_name)}</strong><small> · PO ${esc(byId(r.request_line_id).po)} / ${esc(byId(r.request_line_id).line)}</small></span><span class="stock-field"><span>Quantity to Satisfy</span><input type="text" inputmode="numeric" pattern="[0-9]*" data-group-quantity="${esc(r.request_line_id)}" value="${esc(r.qty_to_satisfy)}" aria-label="Group Quantity to Satisfy for ${esc(byId(r.request_line_id).item.item_name)}"></span></label>`).join("")}</div><p class="stock-guidance">The replacement quantities are physical stock units. The original quantities above are proposed coverage; different products are not silently treated as one-to-one units. The original requester must review this proposal.</p><div data-group-stock></div><button type="button" class="btn btn-secondary btn-small" data-add-replacement>Add Another Replacement Item</button></div>`;
    host.querySelectorAll("[data-group-quantity]").forEach(
      (input) =>
        (input.oninput = () => {
          g.originals.find(
            (r) => r.request_line_id === input.dataset.groupQuantity,
          ).qty_to_satisfy = input.value;
          changed();
        }),
    );
    const stocks = host.querySelector("[data-group-stock]");
    for (const item of g.items) {
      const card = document.createElement("div");
      stocks.append(card);
      renderStockCard(item, card);
    }
    host.querySelector("[data-add-replacement]").onclick = () => {
      const item = newItem();
      g.items.push(item);
      changed();
      renderGroup(g);
      document
        .querySelector(`[data-stock-item="${item.uid}"] [data-search-query]`)
        ?.focus();
    };
    host.querySelector("[data-remove-group]").onclick = () => {
      groups = groups.filter((x) => x !== g);
      g.items.forEach((i) => i.stockSeq++);
      host.remove();
      for (const id of groupIds(g)) {
        const l = lines.get(id);
        l.mode =
          quantity(l.original) > 0n
            ? "original"
            : replacementAllowed
              ? ""
              : "original";
        l.satisfy =
          quantity(l.original) > 0n ? String(quantity(l.original)) : "";
        renderLine(byId(id));
      }
      changed();
      renderGroupBuilder();
    };
  }
  $("processingMethod").onchange = () => {
    $("groupPlanBuilder").hidden = $("processingMethod").value !== "group";
    if (!$("groupPlanBuilder").hidden) renderGroupBuilder();
    scheduleDraft();
  };
  $("createReplacementGroup").onclick = () => {
    const error = $("groupPlanError");
    try {
      if (!replacementAllowed || privateRequest)
        throw Error("Group replacement is not authorized for this request.");
      const rows = [];
      for (const host of $("groupCandidates").querySelectorAll(
        "[data-group-candidate]",
      ))
        if (host.querySelector("[data-group-member]").checked) {
          const rid = host.dataset.groupCandidate,
            l = lines.get(rid),
            o = byId(rid);
          if (
            !l.selected ||
            groupFor(rid) ||
            l.replacements.length ||
            l.mode === "unable"
          )
            throw Error(
              `${o.item.item_name} is no longer available for this group.`,
            );
          const amount = number(
            host.querySelector("[data-group-satisfy]").value,
            `${o.item.item_name}: Quantity to Satisfy`,
          );
          if (amount + originalQty(l) > o.eligible)
            throw Error(
              `${o.item.item_name}: replacement coverage plus original stock exceeds ${fmt(o.eligible)}.`,
            );
          rows.push({ request_line_id: rid, qty_to_satisfy: String(amount) });
        }
      if (!rows.length)
        throw Error(
          "Select at least one requested line and enter its group coverage.",
        );
      const g = {
        uid: `group-${++serial}`,
        label: String(groups.length + 1),
        originals: rows,
        items: [newItem()],
        original_only_stock_proposal: false,
      };
      groups.push(g);
      for (const row of rows) renderLine(byId(row.request_line_id));
      renderGroup(g);
      renderGroupBuilder();
      changed();
      error.hidden = true;
      document
        .getElementById(`stock-group-${g.uid}`)
        .scrollIntoView({ block: "nearest" });
    } catch (e) {
      error.textContent = e.message;
      error.hidden = false;
    }
  };
  function renderPreparation() {
    const host = $("stockPreparationLines");
    host.replaceChildren();
    for (const o of selected()) renderLine(o);
    $("stockPreparationGroups").replaceChildren();
    groups.forEach(renderGroup);
    if ($("processingMethod").value === "group") renderGroupBuilder();
    refreshSummary();
  }
  function setStage(next) {
    stage = next;
    $("originalStep").hidden = next !== 1;
    $("replacementStep").hidden = next !== 2;
    $("reviewStep").hidden = next !== 3;
    const actions = $("stockWorkflowActions");
    const actionsHome = $(next === 3 ? "stockReviewActions" : "stockWorkflowActionsHome");
    if (actions && actionsHome && actions.parentElement !== actionsHome) actionsHome.append(actions);
    $("continueGroup").hidden = next !== 1;
    $("reviewResponse").hidden = next !== 2;
    $("submitGroupOffer").hidden = next !== 3;
    $("downloadDraftSummary").hidden = next !== 3;
    $("backWorkflow").textContent =
      next === 1
        ? "Back to View Request"
        : next === 2
          ? "Back to Requested Items"
          : "Back to Stock Selection";
    document.querySelectorAll("[data-step-target]").forEach((b) => {
      const n = Number(b.dataset.stepTarget);
      if (n === next) b.setAttribute("aria-current", "step");
      else b.removeAttribute("aria-current");
      b.disabled = n === 3 ? !reviewed : n === 2 ? !selected().length : false;
    });
    if (next !== 3) {
      approval.invalidate();
      reviewed = false;
    }
    if (next === 2) renderPreparation();
    refreshSummary();
    scheduleDraft();
  }
  originals.forEach(
    (o) =>
      (o.el.querySelector("[data-original-check]").onchange = (e) => {
        const l = lines.get(o.id);
        if (
          !e.target.checked &&
          (l.original.allocations.length ||
            l.original.picks.length ||
            l.replacements.length ||
            l.suggestions.length ||
            l.mode === "unable" ||
            groupFor(l.id))
        ) {
          e.target.checked = true;
          fail(
            "This requested line has saved preparation details. Clear its selections or remove its shared group before deselecting it. Other line selections remain intact.",
          );
          return;
        }
        l.selected = e.target.checked;
        changed();
        fail("");
      }),
  );
  $("selectAllRequested").onchange = (e) => {
    for (const o of originals) {
      const l = lines.get(o.id);
      if (e.target.checked) l.selected = true;
      else if (
        !l.original.allocations.length &&
        !l.original.picks.length &&
        !l.replacements.length &&
        !l.suggestions.length &&
        l.mode !== "unable" &&
        !groupFor(l.id)
      )
        l.selected = false;
    }
    changed();
  };
  $("continueGroup").onclick = async () => {
    if (checking || busy) return;
    checking = true;
    $("continueGroup").disabled = true;
    try {
      if (!selected().length)
        throw Error(
          "Select at least one requested line to continue to Stock Selection.",
        );
      await revalidate();
      for (const o of selected())
        if (contextError(o))
          throw Error(`${o.item.item_name}: ${contextError(o)}`);
      fail("");
      setStage(2);
      await Promise.all(selected().map((o) => loadLineStocks(lines.get(o.id))));
      saveDraft();
    } catch (e) {
      fail(e.message);
    } finally {
      checking = false;
      $("continueGroup").disabled = false;
    }
  };
  $("backWorkflow").onclick = () => {
    saveDraft();
    fail("");
    if (stage === 1) location.assign(cfg.detailsUrl);
    else setStage(stage - 1);
  };
  document.querySelectorAll("[data-step-target]").forEach(
    (button) =>
      (button.onclick = () => {
        const target = Number(button.dataset.stepTarget);
        if (target === 1) {
          setStage(1);
          fail("");
        } else if (target === 2 && selected().length) {
          if (stage === 1) $("continueGroup").click();
          else setStage(2);
        } else if (target === 3 && reviewed) setStage(3);
      }),
  );
  $("stockLineErrors").onclick = (e) => {
    const link = e.target.closest("[data-error-line]");
    if (!link) return;
    e.preventDefault();
    const id = link.dataset.errorLine,
      l = lines.get(id);
    if (!l.selected) {
      setStage(1);
      byId(id).el.scrollIntoView({ block: "center" });
      byId(id).el.querySelector("input").focus();
      return;
    }
    if (stage !== 2) setStage(2);
    const section = document.querySelector(`[data-stock-line="${id}"]`);
    section.open = true;
    section.scrollIntoView({ block: "center" });
    section
      .querySelector("input:not(:disabled),textarea")
      ?.focus({ preventScroll: true });
  };
  $("groupWarehouseRemarks").oninput = changed;
  function validDate(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(String(value || ""))) return false;
    const parsed = new Date(`${value}T00:00:00Z`);
    return (
      !Number.isNaN(parsed.getTime()) &&
      parsed.toISOString().slice(0, 10) === value
    );
  }
  function timingLabel(value) {
    if (!value?.mode || !validDate(value.from))
      return "Not recorded on this legacy request";
    const label = (iso) =>
      new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", {
        day: "numeric",
        month: "short",
        year: "numeric",
        timeZone: "UTC",
      });
    return value.mode === "RANGE" && validDate(value.to)
      ? `${label(value.from)} – ${label(value.to)}`
      : label(value.from);
  }
  function timingPayload() {
    if (!["CONFIRM", "CHANGE"].includes(deliveryTiming.choice))
      throw Error(
        "Please confirm the requested delivery timing or choose Change Delivery Date.",
      );
    const source =
      deliveryTiming.choice === "CONFIRM" ? requestedTiming : deliveryTiming;
    if (!source || !["SINGLE", "RANGE"].includes(source.mode))
      throw Error(
        deliveryTiming.choice === "CONFIRM"
          ? "This legacy request has no requested timing to confirm. Choose Change Delivery Date and enter the agreed timing."
          : "Please choose the Warehouse delivery date or range.",
      );
    if (!validDate(source.from))
      throw Error("Enter a valid Warehouse delivery date / From date.");
    const to = source.mode === "SINGLE" ? source.from : source.to;
    if (!validDate(to))
      throw Error("Enter a valid Warehouse Delivery To date.");
    if (source.from > to)
      throw Error("Warehouse Delivery From must not be after Delivery To.");
    if (deliveryTiming.choice === "CHANGE" && !deliveryTiming.reason.trim())
      throw Error("Enter a reason for changing the delivery date or range.");
    if (deliveryTiming.reason.length > 2000)
      throw Error(
        "Delivery date change reason must be 2,000 characters or fewer.",
      );
    return {
      choice: deliveryTiming.choice,
      mode: source.mode,
      from: source.from,
      to,
      reason:
        deliveryTiming.choice === "CHANGE" ? deliveryTiming.reason.trim() : "",
    };
  }
  function renderTiming() {
    const host = $("warehouseDeliveryTiming");
    if (!host) return;
    $("requestedDeliveryTiming").textContent = timingLabel(requestedTiming);
    const confirm = host.querySelector(
      '[name="warehouse_delivery_choice"][value="CONFIRM"]',
    );
    confirm.disabled =
      !requestedTiming?.mode || !validDate(requestedTiming.from);
    for (const radio of host.querySelectorAll(
      '[name="warehouse_delivery_choice"]',
    ))
      radio.checked = radio.value === deliveryTiming.choice;
    host.querySelector('[name="warehouse_delivery_mode"]').value=deliveryTiming.mode;
    $("warehouseTimingChange").hidden=deliveryTiming.choice!=="CHANGE";
    $("warehouseTimingDates").dataset.minDate=window.ApexBusinessDates?.today()||'';
    $("warehouseDateFrom").value = deliveryTiming.from;
    $("warehouseDateTo").value = deliveryTiming.to;
    $("warehouseDateReason").value = deliveryTiming.reason;
    window.apexDateRanges?.refresh($("warehouseTimingDates"));
  }
  function timingChanged() {
    $("deliveryTimingError").hidden = true;
    $("deliveryTimingError").textContent = "";
    changed();
  }
  document.querySelectorAll('[name="warehouse_delivery_choice"]').forEach(
    (input) =>
      (input.onchange = () => {
        deliveryTiming.choice = input.value;
        renderTiming();
        timingChanged();
      }),
  );
  document.querySelectorAll('[name="warehouse_delivery_mode"]').forEach(
    (input) =>
      (input.onchange = () => {
        deliveryTiming.mode = input.value;
        renderTiming();
        timingChanged();
      }),
  );
  for (const [id, key] of [
    ["warehouseDateFrom", "from"],
    ["warehouseDateTo", "to"],
    ["warehouseDateReason", "reason"],
  ]) {
    if ($(id))
      $(id).oninput = (event) => {
        deliveryTiming[key] = event.target.value;
        timingChanged();
      };
  }
  $("warehouseTimingDates")?.addEventListener('apex:date-selected',e=>{deliveryTiming.from=e.detail.from;deliveryTiming.to=e.detail.to;deliveryTiming.mode=e.detail.from?(e.detail.from===e.detail.to?'SINGLE':'RANGE'):'';renderTiming();timingChanged();});
  renderTiming();
  function validateAll() {
    showErrors = true;
    const errors = refreshSummary();
    if (errors.length) {
      if (stage === 3) setStage(2);
      throw Error(
        `${errors.length} requested item${errors.length === 1 ? "" : "s"} need correction. Review the highlighted items; other stock selections are retained.`,
      );
    }
    if (groups.length > 2000)
      throw Error("A response supports up to 2,000 replacement groups.");
    const all = allItems();
    for (const item of all) if (item.allocations.length) validateItem(item);
    try {
      timingPayload();
      $("deliveryTimingError").hidden = true;
    } catch (error) {
      $("deliveryTimingError").textContent = error.message;
      $("deliveryTimingError").hidden = false;
      if (stage === 3) setStage(2);
      $("warehouseDeliveryTiming").scrollIntoView({ block: "nearest" });
      throw error;
    }
  }
  const cleanItem = (item) => window.ApexStockQuantities.cleanItem(item);
  function remarks() {
    const notes = originals
      .map((o) => {
        const l = lines.get(o.id);
        return l.comment.trim()
          ? `${o.item.item_code} (PO ${o.po || "—"}, Line ${o.line || "—"}): ${l.comment.trim()}`
          : "";
      })
      .filter(Boolean);
    const text = [$("groupWarehouseRemarks").value.trim(), ...notes]
      .filter(Boolean)
      .join("\n");
    if (text.length > 4000)
      throw Error(
        "Warehouse Reply Remarks and item comments together must not exceed 4,000 characters.",
      );
    return text;
  }
  function payload() {
    if (privateRequest) {
      return {
        submission_key: submissionKey,
        delivery_confirmation: timingPayload(),
        version: cfg.editor.version,
        workflow_cycle: Number(cfg.editor.workflow_cycle || 1),
        warehouse_reply_remarks: remarks(),
        lines: originals.map((o) => {
          const l = lines.get(o.id);
          if (l.mode === "unable")
            return {
              request_line_id: o.id,
              disposition: "UNABLE_TO_SUPPLY",
              unable_remark: l.reason.trim(),
            };
          const items = l.mode === "original" ? [l.original] : l.replacements;
          return {
            request_line_id: o.id,
            disposition: "STOCK_PROPOSED",
            original_qty_consumed: String(
              items.reduce((n, i) => n + quantity(i), 0n),
            ),
            fulfillments: items.map((i) => ({
              item_id: i.item_id,
              physical_qty: String(quantity(i)),
              allocations: cleanItem(i).allocations,
            })),
          };
        }),
      };
    }
    const direct = originals
      .filter((o) => originalQty(lines.get(o.id)) > 0n)
      .map((o) => ({
        request_line_id: o.id,
        ...cleanItem(lines.get(o.id).original),
      }));
    const proposed = groups.map((g) => ({
      mapping_mode: "COLLECTIVE",
      original_only_stock_proposal: g.original_only_stock_proposal === true,
      originals: g.originals.map((r) => ({
        request_line_id: r.request_line_id,
        qty_to_satisfy: String(number(r.qty_to_satisfy, "Quantity to Satisfy")),
      })),
      items: g.items.map(cleanItem),
    }));
    for (const o of originals) {
      const l = lines.get(o.id);
      if (
        !groupFor(o.id) &&
        ["replacement", "mixed"].includes(l.mode) &&
        l.replacements.length
      ) {
        const target = number(l.satisfy, "Quantity to Satisfy"),
          coveredOriginal = originalQty(l);
        if (target <= coveredOriginal)
          throw Error(
            "Replacement coverage must be positive after original selected stock.",
          );
        proposed.push({
          mapping_mode: "COLLECTIVE",
          original_only_stock_proposal: l.fallback === true,
          originals: [
            {
              request_line_id: o.id,
              qty_to_satisfy: String(target - coveredOriginal),
            },
          ],
          items: l.replacements.map(cleanItem),
        });
      }
    }
    return {
      workflow: "STOCK_RESPONSE_V2",
      submission_key: submissionKey,
      delivery_confirmation: timingPayload(),
      version: cfg.editor.version,
        workflow_cycle: Number(cfg.editor.workflow_cycle || 1),
      original_stock: direct,
      groups: proposed,
      unable: originals
        .filter((o) => lines.get(o.id).mode === "unable")
        .map((o) => ({
          request_line_id: o.id,
          unable_remark: lines.get(o.id).reason.trim(),
        })),
      suggestions: originals.flatMap((o) =>
        lines.get(o.id).suggestions.map((s) => ({
          request_line_id: o.id,
          item_id: s.item_id,
          quantity: String(number(s.quantity, "Suggested quantity")),
          remarks: s.remarks,
        })),
      ),
      warehouse_reply_remarks: remarks(),
    };
  }
  function renderPreparedEntries(item, host) {
    if (!host) return;
    if (!item.allocations.length) {
      host.innerHTML =
        '<p class="stock-guidance">Choose eligible stock above, then use Add to Response.</p>';
      return;
    }
    host.innerHTML = `<details class="stock-added-batches" data-added-batches><summary>Added Batches (${item.allocations.length}) · Edit / Remove</summary><ul>${item.allocations.map((a) => `<li><span><strong>${esc(a.batch || a.batch_number || "Batch")}</strong><small>${esc(a.warehouse_code || a.main_location || "—")} · ${esc(a.location || a.location_name || "Warehouse location")}</small></span><span class="stock-added-quantity">${fmt(a.quantity)}</span><button type="button" class="btn btn-ghost btn-small" data-edit-prepared="${esc(a.allocation_id)}">Edit Quantity</button><button type="button" class="btn btn-ghost btn-small" data-remove-prepared="${esc(a.allocation_id)}">Remove</button></li>`).join("")}</ul></details>`;
    host
      .querySelectorAll("[data-edit-prepared]")
      .forEach(
        (button) =>
          (button.onclick = () =>
            editPrepared(item, button.dataset.editPrepared)),
      );
    host
      .querySelectorAll("[data-remove-prepared]")
      .forEach(
        (button) =>
          (button.onclick = () =>
            removePrepared(item, button.dataset.removePrepared)),
      );
  }
  function batchReview(item, editable = false) {
    return `<details class="drq-batch-details stock-compact-batches" data-batches-key="${esc(item.uid)}"><summary>View Batches (${item.allocations.length})</summary>${item.allocations.map((a) => `<div class="drq-batch-card" data-batch-detail="${esc(a.allocation_id)}"><strong>Batch ${esc(a.batch || a.batch_number || "—")}</strong><dl class="drq-batch-facts"><div><dt>MFG</dt><dd>${esc(a.mfg_date || a.manufacture_date || "—")}</dd></div><div><dt>EXP</dt><dd>${esc(a.expiry || a.exp_date || "—")}</dd></div><div><dt>Selected Quantity</dt><dd>${fmt(a.quantity)}</dd></div><div><dt>Warehouse</dt><dd>${esc(a.warehouse_code || a.main_location || "—")}</dd></div><div><dt>Location</dt><dd>${esc(a.location || a.location_name || a.main_location || "Warehouse location")}</dd></div></dl>${editable ? `<div class="stock-card-actions"><button type="button" class="btn btn-ghost btn-small" data-summary-edit="${esc(a.allocation_id)}" data-item-key="${esc(item.uid)}">Edit Quantity</button><button type="button" class="btn btn-ghost btn-small" data-summary-remove="${esc(a.allocation_id)}" data-item-key="${esc(item.uid)}">Remove</button></div>` : ""}</div>`).join("")}</details>`;
  }
  function comparisonName(item, fallback = "Item unavailable") {
    const name = item?.item_name || fallback,
      code = item?.item_code || "";
    return `<strong class="drq-item-inline">${esc(code ? `${name} - ${code}` : name)}</strong>`;
  }
  function comparisonStatus(o) {
    const l = lines.get(o.id),
      n = covered(l),
      uncovered = o.requested > n ? o.requested - n : 0n;
    const status =
      l.mode === "unable"
        ? "Unable to Supply"
        : n === 0n
          ? "Not prepared"
          : uncovered > 0n
            ? `Partial — ${fmt(uncovered)} ${o.uom} Uncovered`
            : "";
    return `${status ? `<small class="drq-coverage-note ${uncovered ? "is-partial" : ""}">${esc(status)}</small>` : ""}${l.comment.trim() ? `<small class="drq-comparison-note">${esc(l.comment)}</small>` : ""}`;
  }
  function comparisonProposal(entry, editable, line = null) {
    let name = editable ? "No stock added yet" : "No allocated stock",
      amount = "—",
      batches = "—";
    if (entry.item) {
      name = comparisonName(entry.item.item);
      if (entry.kind !== "Original")
        name += '<small class="drq-proposal-note">Replacement</small>';
      amount = `<strong>${fmt(quantity(entry.item))}</strong>`;
      batches = batchReview(entry.item, editable);
    } else if (entry.suggestion) {
      name = `${comparisonName(entry.suggestion.item, "Choose suggested Item")}<small class="drq-proposal-note">Suggested alternative — no allocated coverage</small>${entry.suggestion.remarks ? `<small class="drq-comparison-note">${esc(entry.suggestion.remarks)}</small>` : ""}`;
      amount = `<strong>${fmt(entry.suggestion.quantity)}</strong>`;
      batches = "No stock allocated";
    } else if (line?.mode === "unable")
      name = `<span>Unable to Supply</span>${line.reason ? `<small class="drq-comparison-note">${esc(line.reason)}</small>` : ""}`;
    return { name, amount, batches };
  }
  function comparisonRows(o, editable) {
    const l = lines.get(o.id),
      g = groupFor(o.id),
      entries = [];
    if (originalQty(l) > 0n)
      entries.push({ item: l.original, kind: "Original" });
    if (g)
      for (const item of g.items.filter((i) => quantity(i) > 0n))
        entries.push({ item, kind: "Replacement" });
    else
      for (const item of l.replacements.filter((i) => quantity(i) > 0n))
        entries.push({ item, kind: "Replacement" });
    for (const suggestion of l.suggestions) entries.push({ suggestion });
    if (!entries.length) entries.push({ empty: true });
    return entries
      .map((entry, index) => {
        const first = index === 0,
          proposed = comparisonProposal(entry, editable, l),
          requestedCells = first
            ? `<td rowspan="${entries.length}" class="drq-requested-cell">${comparisonName(o.item)}${comparisonStatus(o)}</td><td rowspan="${entries.length}" class="quantity-cell drq-requested-quantity-cell" data-requested-quantity="${esc(o.id)}"><strong>${fmt(o.requested)} ${esc(o.uom)}</strong></td>`
            : "";
        return `<tr ${first ? `id="${editable ? "prepared" : "review"}-line-${esc(o.id)}" data-review-line="${esc(o.id)}"` : ""}>${requestedCells}<td>${proposed.name}</td><td class="quantity-cell">${proposed.amount}</td><td class="drq-batch-details-cell">${proposed.batches}</td></tr>`;
      })
      .join("");
  }
  function comparisonGroupRows(g, editable) {
    // Presentation reads canonical membership and source state; the two lists
    // remain independent instead of implying a row-by-row substitution ratio.
    const members = g.originals.map((r) => byId(r.request_line_id)),
      entries = [];
    for (const o of members) {
      const l = lines.get(o.id);
      if (originalQty(l) > 0n)
        entries.push({ item: l.original, kind: "Original" });
    }
    for (const item of g.items.filter((i) => quantity(i) > 0n))
      entries.push({ item, kind: "Replacement" });
    for (const o of members)
      for (const suggestion of lines.get(o.id).suggestions)
        entries.push({ suggestion });
    const requested = members
      .map((o) => `<li class="drq-group-requested-row" id="${editable ? "prepared" : "review"}-line-${esc(o.id)}" data-review-line="${esc(o.id)}"><div class="drq-group-item">${comparisonName(o.item)}${comparisonStatus(o)}</div><div class="drq-group-qty quantity-cell" data-requested-quantity="${esc(o.id)}" aria-label="Requested Quantity"><strong>${fmt(o.requested)} ${esc(o.uom)}</strong></div></li>`)
      .join("");
    const proposed = entries
      .map((entry) => {
        const value = comparisonProposal(entry, editable);
        return `<li class="drq-group-proposed-row"><div class="drq-group-item">${value.name}</div><div class="drq-group-qty quantity-cell" aria-label="Proposed Quantity">${value.amount}</div><div class="drq-group-batches">${value.batches}</div></li>`;
      })
      .join("");
    return `<tr class="drq-group-caption"><td colspan="5"><strong>Group Replacement</strong><small>Requested coverage is grouped; these lists do not imply item-by-item matching.</small></td></tr><tr class="drq-independent-group"><td colspan="2" class="drq-group-requested-cell"><ul class="drq-group-list drq-group-requested-list" aria-label="Requested items in this replacement group">${requested}</ul></td><td colspan="3" class="drq-group-proposed-cell">${proposed ? `<ul class="drq-group-list drq-group-proposed-list" aria-label="Warehouse proposed items for this replacement group">${proposed}</ul>` : '<p class="drq-group-empty">No stock added to this group yet.</p>'}</td></tr>`;
  }
  function renderComparison(host, editable) {
    if (!host) return;
    const open = new Set(
      [...host.querySelectorAll("details[open][data-batches-key]")].map(
        (el) => el.dataset.batchesKey,
      ),
    );
    const shownGroups = new Set(),
      rows = originals.map((o) => {
        const group = groupFor(o.id);
        if (group && group.originals.length > 1) {
          if (shownGroups.has(group.uid)) return "";
          shownGroups.add(group.uid);
          return `<tbody class="drq-comparison-group" data-comparison-group="group-${esc(group.uid)}">${comparisonGroupRows(group, editable)}</tbody>`;
        }
        return `<tbody class="drq-comparison-group" data-comparison-group="line-${esc(o.id)}">${comparisonRows(o, editable)}</tbody>`;
      }).join("");
    host.innerHTML = `<div class="drq-response-comparison-0195 drq-comparison-minimal-0196"><div class="table-wrap stock-comparison-wrap" tabindex="0" aria-label="Requested versus Warehouse proposed items"><table class="erp-table compact-table drq-comparison-table" data-requested-proposed-table data-no-auto-pagination="true" data-layout-key="delivery_requests.stock_response_comparison" data-layout-defaults="source" data-layout-module="Delivery Requests" data-layout-label="Warehouse Response · Requested and Proposed Items" data-layout-permissions="warehouse_delivery_requests" data-layout-workspaces="healthcare" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;delivery_requests/_stock_response_workflow.html&quot;,&quot;blueprint&quot;:&quot;delivery_requests&quot;,&quot;endpoint&quot;:&quot;delivery_requests.edit_stock_response&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#preparedResponseSummary&quot;,&quot;templates&quot;:[&quot;delivery_requests/group_offer.html&quot;],&quot;alternates&quot;:[{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;delivery_requests/_stock_response_workflow.html&quot;,&quot;blueprint&quot;:&quot;delivery_requests&quot;,&quot;endpoint&quot;:&quot;delivery_requests.edit_stock_response&quot;,&quot;label&quot;:&quot;Warehouse response final review&quot;,&quot;mount&quot;:&quot;#reviewTable&quot;,&quot;templates&quot;:[&quot;delivery_requests/group_offer.html&quot;],&quot;id&quot;:&quot;final-review&quot;}]}" data-layout-access-rules="[[&quot;warehouse_delivery_requests&quot;,&quot;edit&quot;]]"><colgroup><col class="drq-requested-item-col"><col class="drq-requested-qty-col"><col class="drq-proposed-item-col"><col class="drq-proposed-qty-col"><col class="drq-batches-col"></colgroup><thead><tr><th scope="col" data-layout-column="requested_item" data-layout-label="Requested Item" data-layout-required="true" data-layout-fixed="true">Requested Item</th><th scope="col" class="quantity-head" data-layout-column="requested_qty" data-layout-label="Requested Quantity" data-layout-required="true" data-layout-fixed="true">Requested Quantity</th><th scope="col" data-layout-column="warehouse_proposed_item" data-layout-label="Warehouse Proposed Item" data-layout-required="true" data-layout-fixed="true">Warehouse Proposed Item</th><th scope="col" class="quantity-head" data-layout-column="proposed_qty" data-layout-label="Proposed Quantity" data-layout-required="true" data-layout-fixed="true">Proposed Quantity</th><th scope="col" data-layout-column="batch_details" data-layout-label="Batch Details" data-layout-required="true" data-layout-fixed="true">Batch Details</th></tr></thead>${rows}</table></div></div>`;
    for (const details of host.querySelectorAll("[data-batches-key]"))
      details.open = open.has(details.dataset.batchesKey);
    if (editable) {
      host.querySelectorAll("[data-summary-edit]").forEach(
        (button) =>
          (button.onclick = () => {
            const item = allItems().find(
              (i) => i.uid === button.dataset.itemKey,
            );
            if (item) {
              const owner = ownerForItem(item),
                section = document.querySelector(
                  `[data-stock-line="${owner.rid}"]`,
                );
              if (section) {
                section.open = true;
                lines.get(owner.rid).open = true;
              }
              editPrepared(item, button.dataset.summaryEdit);
              stockElement(item)?.scrollIntoView({ block: "nearest" });
            }
          }),
      );
      host.querySelectorAll("[data-summary-remove]").forEach(
        (button) =>
          (button.onclick = () => {
            const item = allItems().find(
              (i) => i.uid === button.dataset.itemKey,
            );
            if (item) removePrepared(item, button.dataset.summaryRemove);
          }),
      );
    }
  }
  function renderPreparedSummary() {
    const summaryItem = (item) => ({
      id: item.item_id,
      item: item.item,
      allocations: item.allocations,
    });
    const signature = JSON.stringify({
      lines: originals.map((o) => {
        const l = lines.get(o.id);
        return {
          id: o.id,
          requested: String(o.requested),
          remaining: String(o.remaining),
          mode: l.mode,
          satisfy: l.satisfy,
          reason: l.reason,
          comment: l.comment,
          original: summaryItem(l.original),
          replacements: l.replacements.map(summaryItem),
          suggestions: l.suggestions,
        };
      }),
      groups: groups.map((g) => ({
        uid: g.uid,
        label: g.label,
        originals: g.originals,
        items: g.items.map(summaryItem),
      })),
    });
    if (signature === preparedSignature) return;
    preparedSignature = signature;
    renderComparison($("preparedResponseSummary"), true);
  }
  function renderReview() {
    renderComparison($("reviewTable"), false);
    $("reviewTotals").innerHTML = $("stockRequestTotals").innerHTML;
    $("reviewRemarks").textContent = remarks()
      ? `Warehouse Reply Remarks: ${remarks()}`
      : "";
    const confirmed = timingPayload();
    $("reviewDeliveryTiming").textContent =
      `Requested delivery: ${timingLabel(requestedTiming)} · Warehouse confirmed delivery: ${timingLabel(confirmed)}${confirmed.choice === "CHANGE" ? ` · Change reason: ${confirmed.reason}` : ""}`;
  }
  $("reviewResponse").onclick = async () => {
    if (checking || busy || sent) return;
    checking = true;
    $("reviewResponse").disabled = true;
    $("reviewResponse").textContent = "Checking Response…";
    try {
      await revalidate();
      await Promise.all(
        allItems()
          .filter((i) => i.item_id)
          .map((i) => loadStock(i, true)),
      );
      validateAll();
      const data = payload();
      renderReview();
      setStage(3);
      fail("");
      const ok = await approval.preview(data);
      if (!ok) {
        reviewed = false;
        const error = $("drqApprovalReason").textContent;
        setStage(2);
        throw Error(
          error ||
            "The response could not be validated. Check the highlighted lines.",
        );
      }
      authoritativeCoverage = approval.coverage?.() || null;
      reviewed = true;
      renderReview();
      refreshSummary();
      saveDraft();
      $("reviewStep").scrollIntoView({ block: "start" });
    } catch (e) {
      fail(e.message);
    } finally {
      checking = false;
      $("reviewResponse").disabled = false;
      $("reviewResponse").textContent = "Review & Send";
    }
  };
  $("submitGroupOffer").onclick = async () => {
    if (busy || sent || stage !== 3 || !reviewed) return;
    busy = true;
    const button = $("submitGroupOffer");
    button.disabled = true;
    button.textContent = "Sending Response…";
    let frozen = [];
    try {
      validateAll();
      const data = approval.attach(payload());
      frozen = [...root.querySelectorAll("button,input,textarea,select")].map(
        (el) => [el, el.disabled],
      );
      frozen.forEach(([el]) => (el.disabled = true));
      const response = await api(cfg.sendUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
      });
      sent = true;
      if(response.coverage && window.ApexDeliveryCoverage) { authoritativeCoverage = response.coverage; refreshCoverage(); }
      clearTimeout(draftTimer);
      let cleanupWarning = "";
      try {
        storage.removeItem(draftKey);
        storage.removeItem(legacyKey);
      } catch (_) {
        cleanupWarning =
          "The response is saved, but this browser could not clear its local draft.";
      }
      $("groupError").classList.add("stock-success");
      fail(
        [
          response.message || "Warehouse response saved.",
          ...(response.warnings || []),
          cleanupWarning,
        ]
          .filter(Boolean)
          .join(" "),
      );
      $("offerSummary").textContent =
        `Saved ${response.offer_ref || "Warehouse response"}${response.request_status ? ` · ${response.request_status}` : ""}`;
      const link = document.createElement("a");
      link.className = "btn btn-primary";
      link.href = cfg.detailsUrl;
      link.textContent = "Open Saved Request";
      button.after(link);
      button.hidden = true;
      document.dispatchEvent(
        new CustomEvent("apex:warehouse-response-saved", { detail: response }),
      );
    } catch (e) {
      frozen.forEach(([el, disabled]) => (el.disabled = disabled));
      button.disabled = false;
      saveDraft();
      fail(e.message);
      if (e.data?.line_errors?.length) {
        setStage(2);
        showErrors = true;
        refreshSummary();
      }
    } finally {
      busy = false;
      if (!sent) button.textContent = "Send Warehouse Response";
    }
  };
  $("downloadDraftSummary").onclick = async () => {
    if (stage !== 3 || busy || sent) return;
    const button = $("downloadDraftSummary");
    button.disabled = true;
    try {
      validateAll();
      const response = await fetch(cfg.draftPdfUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          Accept: "application/pdf",
          "Content-Type": "application/json",
          "X-CSRFToken": csrf,
        },
        body: JSON.stringify(payload()),
      });
      if (
        !response.ok ||
        !(response.headers.get("content-type") || "").includes(
          "application/pdf",
        )
      )
        throw Error(
          `The draft PDF could not be generated (HTTP ${response.status}). Your stock selections are retained.`,
        );
      const blob = await response.blob(),
        url = URL.createObjectURL(blob),
        link = document.createElement("a");
      link.href = url;
      link.download = `Delivery_Request_${cfg.requestId}_DRAFT_Summary.pdf`;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (e) {
      fail(e.message);
    } finally {
      button.disabled = false;
    }
  };
  function serialItem(item) {
    return {
      ...item,
      stock: null,
      loading: false,
      error: "",
      stockSeq: 0,
      searchSeq: 0,
    };
  }
  function draftState() {
    return {
      v: 4,
      workspace: cfg.workspace,
      requestId: String(cfg.requestId),
      actorId: String(cfg.actorId || "fixture"),
      time: Date.now(),
      submissionKey,
      deliveryTiming: clone(deliveryTiming),
      serial,
      stage,
      processingMethod: $("processingMethod").value,
      lines: [...lines].map(([id, l]) => [
        id,
        {
          ...l,
          serverError: "",
          original: serialItem(l.original),
          replacements: l.replacements.map(serialItem),
          suggestions: clone(l.suggestions),
        },
      ]),
      groups: groups.map((g) => ({ ...g, items: g.items.map(serialItem) })),
      remarks: $("groupWarehouseRemarks").value,
    };
  }
  function saveDraft() {
    if (sent || draftControls?.isPending()) return false;
    try {
      const meaningful =
        groups.length ||
        deliveryTiming.choice ||
        $("groupWarehouseRemarks").value.trim() ||
        [...lines.values()].some(
          (l) =>
            l.selected ||
            l.original.allocations.length ||
            l.original.picks.length ||
            l.replacements.length ||
            l.suggestions.length ||
            l.mode === "unable" ||
            l.satisfy.trim() ||
            l.reason.trim() ||
            l.comment.trim(),
        );
      if (!meaningful) {
        storage.removeItem(draftKey);
        storage.removeItem(legacyKey);
        return false;
      }
      const state = draftState();
      const encoded = JSON.stringify(state);
      if (encoded.length > 1500000) throw Error("Draft size limit");
      storage.setItem(draftKey, encoded);
      storage.removeItem(legacyKey);
      return true;
    } catch (_) {
      return false;
    }
  }
  function validDraft(state) {
    if (
      !state ||
      ![1, 2, 3, 4].includes(state.v) ||
      Date.now() - state.time > 86400000 ||
      (state.workspace && state.workspace !== cfg.workspace)
    )
      return false;
    if (state.v >= 3)
      return (
        (!state.requestId ||
          String(state.requestId) === String(cfg.requestId)) &&
        (!state.actorId ||
          String(state.actorId) === String(cfg.actorId || "fixture")) &&
        Array.isArray(state.lines) &&
        state.lines.every(
          ([id, l]) => byId(id) && String(l.id) === String(id),
        ) &&
        Array.isArray(state.groups) &&
        state.groups.every((g) =>
          g.originals.every((o) => byId(o.request_line_id)),
        )
      );
    return (
      Array.isArray(state.direct) &&
      Array.isArray(state.groups) &&
      Array.isArray(state.form) &&
      state.form.every((r) => byId(r.id)) &&
      state.groups.every((g) =>
        g.originals.every((o) => byId(o.request_line_id)),
      )
    );
  }
  function restoreItem(raw, kind) {
    const item = newItem(raw, kind);
    item.warehouse = raw.warehouse || "";
    item.location = raw.location || "";
    item.query = raw.query || "";
    item.page = raw.page || 1;
    return item;
  }
  function loadLegacy(state) {
    for (const [rid, item] of state.direct || []) {
      const l = lines.get(String(rid));
      if (!l) continue;
      l.original = restoreItem(item, "original");
      l.selected = true;
      l.mode = "original";
      l.satisfy = String(quantity(l.original));
    }
    for (const raw of state.groups || []) {
      const ids = raw.originals.map((r) => ({
        request_line_id: String(r.request_line_id),
        qty_to_satisfy: String(r.qty_to_satisfy),
      }));
      if (ids.length === 1) {
        const l = lines.get(ids[0].request_line_id);
        l.replacements = (raw.items || []).map((i) =>
          restoreItem(i, "replacement"),
        );
        l.mode = quantity(l.original) > 0n ? "mixed" : "replacement";
        l.satisfy = String(whole(ids[0].qty_to_satisfy) + quantity(l.original));
        l.selected = true;
        l.fallback = Boolean(
          raw.originalOnlyProposal || raw.original_only_stock_proposal,
        );
      } else {
        const g = {
          uid: `group-${++serial}`,
          label: String(groups.length + 1),
          originals: ids,
          items: (raw.items || []).map((i) => restoreItem(i, "replacement")),
          original_only_stock_proposal: false,
        };
        groups.push(g);
        ids.forEach((r) => {
          lines.get(r.request_line_id).selected = true;
        });
      }
    }
    for (const row of state.form || []) {
      const l = lines.get(String(row.id));
      if (!l) continue;
      l.selected = Boolean(row.checked) || l.selected;
      l.reason = row.reason || "";
      if (row.unable) {
        l.mode = "unable";
        l.selected = true;
      }
      if (!l.satisfy && row.satisfy) l.satisfy = String(row.satisfy);
      if (!l.mode && row.supply) l.mode = row.supply;
    }
    for (const u of state.unable || []) {
      const l = lines.get(String(u.request_line_id));
      if (l) {
        l.mode = "unable";
        l.reason = u.unable_remark || "";
        l.selected = true;
      }
    }
    for (const s of state.suggestions || []) {
      const l = lines.get(String(s.request_line_id));
      if (l) {
        l.suggestions.push({
          ...s,
          uid: `suggestion-${++serial}`,
          item_id: String(s.item_id),
          item: s.item || {},
          quantity: String(s.quantity),
          remarks: s.remarks || "",
        });
        l.selected = true;
      }
    }
    const active = state.active;
    if (active?.draft) {
      const rids =
        active.kind === "original"
          ? [String(active.rid)]
          : (state.groups || [])
              .find((g) => g.uid === active.groupUid)
              ?.originals.map((r) => String(r.request_line_id)) || [];
      if (rids.length) {
        const item = restoreItem(
          active.draft,
          active.kind === "original" ? "original" : "replacement",
        );
        item.legacyPendingInputs = active.inputs || {};
        if (active.kind === "original") {
          const l = lines.get(rids[0]);
          l.original = item;
          l.selected = true;
          l.mode = l.replacements.length ? "mixed" : "original";
        } else {
          const group = groups.find(
              (g) =>
                g.originals.length === rids.length &&
                g.originals.every((r) => rids.includes(r.request_line_id)),
            ),
            list = group ? group.items : lines.get(rids[0]).replacements;
          const idx = list.findIndex((i) => i.item_id === item.item_id);
          if (idx >= 0) list[idx] = item;
          else list.push(item);
          lines.get(rids[0]).selected = true;
        }
      }
    }
  }
  function previewState(state) {
    if (state.v < 3) return state;
    const direct = [],
      proposed = [...(state.groups || [])],
      form = [],
      suggestions = [];
    for (const [rid, l] of state.lines) {
      if (l.original.allocations.length) direct.push([rid, l.original]);
      if (l.replacements.length) {
        const original = l.original.allocations.reduce(
            (n, a) => n + whole(a.quantity),
            0n,
          ),
          target = whole(l.satisfy);
        proposed.push({
          originals: [
            {
              request_line_id: rid,
              qty_to_satisfy: String(
                target > original ? target - original : 0n,
              ),
            },
          ],
          items: l.replacements,
        });
      }
      form.push({
        id: rid,
        checked: l.selected,
        satisfy: l.satisfy,
        unable: l.mode === "unable",
        reason: l.reason,
        supply: l.mode,
      });
      for (const s of l.suggestions || [])
        suggestions.push({ ...s, request_line_id: rid });
    }
    return { ...state, direct, groups: proposed, form, suggestions };
  }
  async function restoreDraft(state, server = false) {
    try {
      if (server) {
        loadLegacy({
          direct: (state.original_stock || []).map((i) => [
            String(i.request_line_id),
            i,
          ]),
          groups: state.groups || [],
          suggestions: state.suggestions || [],
          unable: state.unable || [],
          form: [],
        });
      } else if (state.v >= 3) {
        for (const [id, raw] of state.lines) {
          const l = lines.get(String(id));
          Object.assign(l, {
            ...raw,
            id: String(id),
            serverError: "",
            original: restoreItem(raw.original, "original"),
            replacements: (raw.replacements || []).map((i) =>
              restoreItem(i, "replacement"),
            ),
            suggestions: (raw.suggestions || []).map((s) => ({
              ...s,
              uid: `suggestion-${++serial}`,
              item_id: String(s.item_id),
            })),
          });
        }
        groups = state.groups.map((g) => ({
          ...g,
          uid: `group-${++serial}`,
          items: g.items.map((i) => restoreItem(i, "replacement")),
        }));
        if (/^[0-9a-f-]{36}$/i.test(state.submissionKey || ""))
          submissionKey = state.submissionKey;
      } else loadLegacy(state);
      const restoredTiming = !server
        ? state.deliveryTiming
        : cfg.editor.delivery_timing;
      if (restoredTiming) {
        const proposed = restoredTiming.proposed || restoredTiming;
        deliveryTiming = {
          choice: String(restoredTiming.choice || ""),
          mode: String(proposed.mode || ""),
          from: String(proposed.from || ""),
          to: String(proposed.to || ""),
          reason: String(restoredTiming.reason || ""),
        };
      }
      renderTiming();
      if (!server) $("groupWarehouseRemarks").value = state.remarks || "";
      $("processingMethod").value =
        state.processingMethod === "group" && !privateRequest
          ? "group"
          : "item";
      $("groupPlanBuilder").hidden = $("processingMethod").value !== "group";
      const resume = Number(state.stage) || 1;
      setStage(resume === 1 ? 1 : 2);
      await revalidate();
      await Promise.all(
        allItems()
          .filter((i) => i.item_id)
          .map((i) => loadStock(i, true)),
      );
      showErrors = false;
      refreshSummary();
      $("awDraftStatus").textContent =
        "Draft restored to its requested lines. Current stock has been rechecked; no Inventory has been reserved.";
      if (resume === 3) {
        await $("reviewResponse").onclick();
      }
      saveDraft();
      return true;
    } catch (e) {
      fail(`Draft selections were retained. ${e.message}`);
      saveDraft();
      return true;
    }
  }
  function resetDraft() {
    for (const o of originals) {
      const l = lines.get(o.id);
      Object.assign(l, {
        selected: false,
        mode: replacementAllowed ? "" : "original",
        satisfy: "",
        reason: "",
        comment: "",
        open: true,
        original: newItem(o.item, "original"),
        replacements: [],
        suggestions: [],
        fallback: false,
        serverError: "",
      });
    }
    groups = [];
    deliveryTiming = { choice: "", mode: "", from: "", to: "", reason: "" };
    renderTiming();
    submissionKey = uuid();
    showErrors = false;
    $("groupWarehouseRemarks").value = "";
    try {
      storage.removeItem(draftKey);
      storage.removeItem(legacyKey);
    } catch (_) {
      fail(
        "The draft was cleared from this page, but browser privacy settings prevented removing its stored copy.",
      );
    }
    setStage(1);
    // Discard must not recreate an empty draft through the stage-change timer.
    clearTimeout(draftTimer);
  }
  let stored = null;
  try {
    const candidate = JSON.parse(
      storage.getItem(draftKey) || storage.getItem(legacyKey) || "null",
    );
    if (validDraft(candidate)) stored = candidate;
  } catch (_) {}
  const saved = cfg.editor.stock_response;
  const hasServerDraft = Boolean(
    saved &&
      ((saved.original_stock || []).length ||
        (saved.groups || []).length ||
        (saved.unable || []).length ||
        (saved.suggestions || []).length),
  );
  applyContext({ celiac_validation: cfg.celiacValidation || {} });
  setStage(1);
  clearTimeout(draftTimer);
  draftControls = window.ApexWarehouseDrafts?.mount({
    state: stored ? previewState(stored) : hasServerDraft ? saved : null,
    server: !stored && hasServerDraft,
    originals,
    workspace: cfg.workspaceLabel,
    timing: cfg.editor.delivery_timing,
    onContinue: () => {
      restoreDraft(stored || saved, !stored);
      return true;
    },
    onDiscard: resetDraft,
  });
  document.querySelectorAll("[data-aw-save-draft]").forEach(
    (button) =>
      (button.onclick = () => {
        $("awDraftStatus").textContent = saveDraft()
          ? "Draft saved in this browser tab, including each line’s stock and location selections. No Inventory is reserved."
          : "The draft could not be saved in this browser tab. Keep this page open.";
      }),
  );
  window.addEventListener("beforeunload", () => {
    clearTimeout(draftTimer);
    saveDraft();
  });
})();
