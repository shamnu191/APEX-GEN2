/* Explicit browser-draft review. Stored choices are inert until Continue Draft. */
(() => {
  "use strict";
  const esc = (value) =>
    String(value ?? "").replace(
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
  const fmt = (value) =>
    /^\d+$/.test(String(value ?? ""))
      ? BigInt(String(value)).toLocaleString()
      : esc(value || "—");
  const $ = (id) => document.getElementById(id);
  function preview(state, originals, workspace, server = false, timing = null) {
    const direct = server
      ? (state.original_stock || []).map((item) => [
          String(item.request_line_id),
          item,
        ])
      : state.direct || [];
    const safeQuantity = (value) =>
      /^\d+$/.test(String(value ?? "")) ? BigInt(String(value)) : 0n;
    const groups = state.groups || [],
      form = state.form || [],
      unable = state.unable || [];
    const amount = (item) =>
      (item.allocations || []).reduce(
        (n, a) =>
          n +
          (/^\d+$/.test(String(a.quantity)) ? BigInt(String(a.quantity)) : 0n),
        0n,
      );
    const batchDetails = (item) =>
      `<details class="drq-batch-details"><summary>View Batches (${(item.allocations || []).length})</summary>${(item.allocations || []).map((a) => `<div class="drq-batch-card"><strong>Batch ${esc(a.batch || a.batch_number || "—")}</strong><dl class="drq-batch-facts"><div><dt>MFG</dt><dd>${esc(a.mfg_date || a.manufacture_date || "—")}</dd></div><div><dt>EXP</dt><dd>${esc(a.expiry || a.exp_date || "—")}</dd></div><div><dt>Selected Quantity</dt><dd>${fmt(a.quantity)}</dd></div><div><dt>Warehouse</dt><dd>${esc(a.warehouse_code || a.main_location || "—")}</dd></div><div><dt>Location</dt><dd>${esc(a.location || a.location_name || "Warehouse location")}</dd></div></dl></div>`).join("")}</details>`;
    const itemName = (item, fallback = null) => {
      const name = item?.item_name || fallback?.item_name || "Item unavailable",
        code = item?.item_code || fallback?.item_code || "";
      return `<strong class="drq-item-inline">${esc(code ? `${name} - ${code}` : name)}</strong>`;
    };
    const linePreview = (o) => {
      const f = form.find((row) => String(row.id) === o.id) || {},
        u = unable.find((row) => String(row.request_line_id) === o.id);
      const group = groups.find((g) =>
        g.originals.some((r) => String(r.request_line_id) === o.id),
      );
      const entries = direct
        .filter(([id]) => String(id) === o.id)
        .map(([, item]) => ({ item, kind: "Original", original: o }));
      const directQty = entries.reduce((n, e) => n + amount(e.item), 0n);
      const requested = BigInt(String(o.requested)),
        replacement = group?.items?.some((item) => amount(item) > 0n)
          ? safeQuantity(
              group.originals.find((r) => String(r.request_line_id) === o.id)
                .qty_to_satisfy,
            )
          : 0n;
      const covered = directQty + replacement,
        uncovered = requested > covered ? requested - covered : 0n;
      const reason = f.reason || u?.unable_remark || "",
        isUnable = f.unable || u;
      const status = isUnable
        ? "Unable to Supply"
        : covered === 0n
          ? "Not prepared"
          : uncovered > 0n
            ? `Partial — ${fmt(uncovered)} Uncovered`
            : "";
      return { o, group, entries, requested, reason, isUnable, status, uncovered };
    };
    const requestedName = (line) =>
      `${itemName(line.o.item)}${line.status ? `<small class="drq-coverage-note ${line.uncovered ? "is-partial" : ""}">${esc(line.status)}</small>` : ""}`;
    const suggestionEntries = (o) =>
      (state.suggestions || [])
        .filter((row) => String(row.request_line_id) === o.id)
        .map((suggestion) => ({ suggestion }));
    const groupEntries = (group) =>
      (group.items || [])
        .filter((item) => (item.allocations || []).length)
        .map((item) => ({ item, kind: "Replacement" }));
    const proposedCells = (entry, line = null) => {
      let proposed = "No stock added yet",
        qty = "—",
        batches = "—";
      if (entry.item) {
        proposed = itemName(entry.item.item || entry.item, entry.original?.item);
        if (entry.kind !== "Original")
          proposed += '<small class="drq-proposal-note">Replacement</small>';
        qty = fmt(amount(entry.item));
        batches = batchDetails(entry.item);
      } else if (entry.suggestion) {
        proposed = `${itemName(entry.suggestion.item || entry.suggestion)}<small class="drq-proposal-note">Suggested alternative — no allocated coverage</small>${entry.suggestion.remarks ? `<small class="drq-comparison-note">${esc(entry.suggestion.remarks)}</small>` : ""}`;
        qty = fmt(entry.suggestion.quantity);
        batches = "No stock allocated";
      } else if (line?.isUnable)
        proposed = `<span>Unable to Supply</span>${line.reason ? `<small class="drq-comparison-note">${esc(line.reason)}</small>` : ""}`;
      return { proposed, qty, batches };
    };
    const shownGroups = new Set();
    const rows = originals.map((o) => {
      const line = linePreview(o),
        group = line.group;
      if (group && group.originals.length > 1) {
        if (shownGroups.has(group)) return "";
        shownGroups.add(group);
        const members = group.originals.map((r) =>
          linePreview(originals.find((row) => row.id === String(r.request_line_id))),
        );
        const entries = [
          ...members.flatMap((member) => member.entries),
          ...groupEntries(group),
          ...members.flatMap((member) => suggestionEntries(member.o)),
        ];
        const requested = members
          .map((member) => `<li class="drq-group-requested-row" id="draft-line-${esc(member.o.id)}" data-review-line="${esc(member.o.id)}"><div class="drq-group-item">${requestedName(member)}</div><div class="drq-group-qty quantity-cell" data-requested-quantity="${esc(member.o.id)}" aria-label="Requested Quantity">${fmt(member.requested)}</div></li>`)
          .join("");
        const proposed = entries
          .map((entry) => {
            const value = proposedCells(entry);
            return `<li class="drq-group-proposed-row"><div class="drq-group-item">${value.proposed}</div><div class="drq-group-qty quantity-cell" aria-label="Proposed Quantity">${value.qty}</div><div class="drq-group-batches">${value.batches}</div></li>`;
          })
          .join("");
        return `<tbody class="drq-comparison-group" data-comparison-group="group-${esc(group.uid || group.id || group.originals[0].request_line_id)}"><tr class="drq-group-caption"><td colspan="5"><strong>Group Replacement</strong><small>Requested coverage is grouped; these lists do not imply item-by-item matching.</small></td></tr><tr class="drq-independent-group"><td colspan="2" class="drq-group-requested-cell"><ul class="drq-group-list drq-group-requested-list" aria-label="Requested items in this replacement group">${requested}</ul></td><td colspan="3" class="drq-group-proposed-cell">${proposed ? `<ul class="drq-group-list drq-group-proposed-list" aria-label="Warehouse proposed items for this replacement group">${proposed}</ul>` : '<p class="drq-group-empty">No stock added to this group yet.</p>'}</td></tr></tbody>`;
      }
      const entries = [
        ...line.entries,
        ...(group ? groupEntries(group) : []),
        ...suggestionEntries(o),
      ];
      if (!entries.length) entries.push({ empty: true });
      return `<tbody class="drq-comparison-group" data-comparison-group="line-${esc(o.id)}">${entries
        .map((entry, index) => {
          const value = proposedCells(entry, line);
          return `<tr ${index === 0 ? `id="draft-line-${esc(o.id)}" data-review-line="${esc(o.id)}"` : ""}>${index === 0 ? `<td rowspan="${entries.length}" class="drq-requested-cell">${requestedName(line)}</td><td rowspan="${entries.length}" class="quantity-cell drq-requested-quantity-cell" data-requested-quantity="${esc(o.id)}">${fmt(line.requested)}</td>` : ""}<td>${value.proposed}</td><td class="quantity-cell">${value.qty}</td><td class="drq-batch-details-cell">${value.batches}</td></tr>`;
        })
        .join("")}</tbody>`;
    });
    const saved = state.deliveryTiming || {},
      chosen = saved.choice === "CONFIRM" ? timing?.requested : saved;
    const requestedLabel =
      timing?.requested?.label ||
      (timing?.requested?.from
        ? `${timing.requested.from}${timing.requested.mode === "RANGE" ? ` – ${timing.requested.to}` : ""}`
        : "Not recorded");
    const savedLabel = chosen?.from
      ? `${chosen.from}${chosen.mode === "RANGE" ? ` – ${chosen.to}` : ""}`
      : "Confirmation not yet selected";
    $("warehouseDraftContents").innerHTML =
      `<p><strong>Requested delivery:</strong> ${esc(requestedLabel)} · <strong>Saved Warehouse timing:</strong> ${esc(savedLabel)}${saved.reason ? ` · ${esc(saved.reason)}` : ""}</p><div class="drq-response-comparison-0195 drq-comparison-minimal-0196"><div class="table-wrap" tabindex="0" aria-label="Saved requested versus Warehouse proposed items"><table class="erp-table compact-table drq-comparison-table" data-requested-proposed-table data-no-auto-pagination="true" data-layout-key="delivery_requests.saved_draft_comparison" data-layout-defaults="source" data-layout-module="Delivery Requests" data-layout-label="Warehouse Response · Saved Draft Comparison" data-layout-permissions="warehouse_delivery_requests" data-layout-workspaces="healthcare" data-layout-context="{&quot;kind&quot;:&quot;modal&quot;,&quot;template&quot;:&quot;delivery_requests/_draft_controls.html&quot;,&quot;blueprint&quot;:&quot;delivery_requests&quot;,&quot;endpoint&quot;:&quot;delivery_requests.edit_stock_response&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#warehouseDraftContents&quot;,&quot;templates&quot;:[&quot;delivery_requests/group_offer.html&quot;]}" data-layout-access-rules="[[&quot;warehouse_delivery_requests&quot;,&quot;edit&quot;]]"><colgroup><col class="drq-requested-item-col"><col class="drq-requested-qty-col"><col class="drq-proposed-item-col"><col class="drq-proposed-qty-col"><col class="drq-batches-col"></colgroup><thead><tr><th scope="col" data-layout-column="requested_item" data-layout-label="Requested Item" data-layout-required="true" data-layout-fixed="true">Requested Item</th><th scope="col" class="quantity-head" data-layout-column="requested_qty" data-layout-label="Requested Quantity" data-layout-required="true" data-layout-fixed="true">Requested Quantity</th><th scope="col" data-layout-column="warehouse_proposed_item" data-layout-label="Warehouse Proposed Item" data-layout-required="true" data-layout-fixed="true">Warehouse Proposed Item</th><th scope="col" class="quantity-head" data-layout-column="proposed_qty" data-layout-label="Proposed Quantity" data-layout-required="true" data-layout-fixed="true">Proposed Quantity</th><th scope="col" data-layout-column="batch_details" data-layout-label="Batch Details" data-layout-required="true" data-layout-fixed="true">Batch Details</th></tr></thead>${rows.join("")}</table></div></div>`;
    const pending = (state.lines || [])
      .flatMap(([, line]) => [line.original, ...(line.replacements || [])])
      .concat(groups.flatMap((g) => g.items || []))
      .filter((item) => item?.picks?.length).length;
    const issues = [];
    if (pending || state.active?.dirty)
      issues.push(
        "Pending stock selections are retained separately and must be applied with Add to Response after continuing.",
      );
    if (state.active?.loadError) issues.push(state.active.loadError);
    if (groups.some((g) => !g.items?.length))
      issues.push("A replacement selection has no stock item added yet.");
    $("warehouseDraftValidation").textContent =
      `${workspace} · Saved step ${state.stage || 1}. Not yet revalidated. ${issues.join(" ")} Stock and timing will be rechecked when you continue and send.`;
  }
  const hint = $("warehouseDraftLinkHint");
  if (hint) {
    try {
      const d = hint.dataset,
        cycleSuffix = Number(d.cycle || 1) > 1 ? `:cycle-${d.cycle}` : "",
        key = `apexWarehouseDraft:${d.workspace}:${d.actor}:${d.request}:${d.version}${cycleSuffix}`,
        legacy = cycleSuffix ? key : `apexWarehouseDraft:${d.actor}:${d.request}:${d.version}`;
      const state = JSON.parse(
        window.ApexWorkspaceStorage.session.getItem(key) ||
          window.ApexWorkspaceStorage.session.getItem(legacy) ||
          "null",
      );
      if (
        state &&
        (!state.workspace || state.workspace === d.workspace) &&
        [1, 2, 3, 4].includes(state.v) &&
        Date.now() - state.time < 86400000
      )
        hint.hidden = false;
    } catch (_) {}
  }
  window.ApexWarehouseDrafts = {
    mount(options) {
      const panel = $("warehouseDraftAvailable");
      if (!panel) return null;
      let pending = Boolean(options.state),
        state = options.state;
      panel.hidden = !pending;
      if ($("groupOffer")) $("groupOffer").inert = pending;
      $("warehouseDraftDescription").textContent = options.server
        ? "Previous response selections are available for this revision. Continue to load them."
        : "Saved in this browser tab for this workspace, user and request. Stock is not committed.";
      $("warehouseDiscardDraft").hidden = Boolean(options.server);
      const continueDraft = () => {
        if (!pending) return;
        pending = false;
        if ($("groupOffer")) $("groupOffer").inert = false;
        if (options.onContinue() === false) {
          pending = true;
          if ($("groupOffer")) $("groupOffer").inert = true;
          return;
        }
        panel.hidden = true;
        $("warehouseDraftPreview").close();
        const status = $("awDraftStatus");
        if (status)
          status.textContent =
            "Draft continued. Review the revalidated stock before sending.";
      };
      $("warehouseViewDraft").onclick = () => {
        preview(
          state,
          options.originals,
          options.workspace,
          options.server,
          options.timing,
        );
        $("warehouseDraftPreview").showModal();
      };
      $("warehouseCloseDraft").onclick = () =>
        $("warehouseDraftPreview").close();
      $("warehouseContinueDraft").onclick = continueDraft;
      $("warehouseContinueFromPreview").onclick = continueDraft;
      $("warehouseDiscardDraft").onclick = async () => {
        const confirmed = window.erpConfirm
          ? await window.erpConfirm({
              title: "Discard Warehouse Draft?",
              message:
                "Remove this unsent response draft for this request. Submitted responses and stock movements remain in history.",
              confirmText: "Discard Draft",
              cancelText: "Keep Draft",
              danger: true,
            })
          : window.confirm("Discard this unsent Warehouse response draft?");
        if (!confirmed) return;
        options.onDiscard();
        pending = false;
        state = null;
        panel.hidden = true;
        if ($("groupOffer")) $("groupOffer").inert = false;
        $("warehouseDraftPreview").close();
        const status = $("awDraftStatus");
        if (status)
          status.textContent =
            "Unsent draft discarded. Choose stock explicitly to start again.";
      };
      if (pending) {
        const intent = new URLSearchParams(location.search).get("draft");
        queueMicrotask(() => {
          if (intent === "view") $("warehouseViewDraft").click();
          else if (intent === "continue") continueDraft();
        });
      }
      return { isPending: () => pending };
    },
  };
})();
