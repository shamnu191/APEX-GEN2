(() => {
  const page = document.getElementById('pendingLineAllocationPage');
  if (!page || !window.erpPhase4) return;
  const { fetchJson, escapeHtml } = window.erpPhase4;
  const goodQty = Number(page.dataset.goodQty || 0);
  const batchBox = document.getElementById('pendingBatchRows');
  const addBatch = document.getElementById('pendingAddBatch');
  const confirm = document.getElementById('pendingConfirmAllocation');
  const error = document.getElementById('pendingAllocationError');
  const totalEl = document.getElementById('pendingBatchTotal');
  const remainingEl = document.getElementById('pendingBatchRemaining');
  const remainingCard = document.getElementById('pendingBatchRemainingCard');
  const freeLocationsOnly = document.getElementById('pendingFreeLocationsOnly');
  const warehouseFilter = document.getElementById('pendingWarehouseFilter');
  const placementMode = page.dataset.placementMode === '1';
  const placementWarehouseId = page.dataset.placementWarehouseId || '';
  // Stable within this page submission, including safe network retries.
  const placementToken = (window.crypto?.randomUUID?.() || (() => {
    const bytes = new Uint8Array(16); window.crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
  })());
  const money = v => Number(v || 0).toLocaleString('en-US');
  const intValue = value => /^\d+$/.test(String(value ?? '').trim()) ? Number(value) : NaN;

  const showError = message => { error.textContent = message; error.hidden = !message; };

  function locationRow(card) {
    const row = document.createElement('div');
    row.className = 'pending-location-row';
    row.innerHTML = `<div class="remote-field"><input class="pending-location-id" type="hidden"><input class="pending-location-search" type="search" autocomplete="off" placeholder="Search Location"><button class="btn btn-secondary pending-location-find" type="button">Search</button><div class="lookup-results pending-location-results" hidden></div></div><input class="pending-location-qty" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" data-no-wheel="1" placeholder="Qty"><button class="btn btn-icon-danger pending-remove-location" type="button" aria-label="Remove location">×</button>`;
    card.querySelector('.pending-location-rows').append(row);
    const search = row.querySelector('.pending-location-search');
    const hidden = row.querySelector('.pending-location-id');
    const results = row.querySelector('.pending-location-results');
    const lookup = async () => {
      const q = search.value.trim();
      const freeOnly = Boolean(freeLocationsOnly?.checked);
      const warehouseId = warehouseFilter?.value || '';
      if (!warehouseId) { results.hidden = true; results.innerHTML = ''; showError('Select a Warehouse before choosing Locations.'); return; }
      if (!q && !freeOnly) { results.hidden = true; results.innerHTML = ''; refresh(); return; }
      try {
        const params = new URLSearchParams();
        if (q) params.set('q', q);
        params.set('warehouse_id', warehouseId);
        if (freeOnly) params.set('free_only', '1');
        const data = await fetchJson(`${page.dataset.locationLookupUrl}?${params.toString()}`);
        results.innerHTML = '';
        (data.results || []).forEach(item => {
          const button = document.createElement('button');
          button.type = 'button'; button.className = 'lookup-option';
          button.innerHTML = `<strong>${escapeHtml(item.label || '')}</strong>`;
          button.addEventListener('click', () => { hidden.value = item.id; search.value = item.label; results.hidden = true; refresh(); });
          results.append(button);
        });
        results.hidden = !results.children.length;
      } catch { results.hidden = true; }
    };
    search.addEventListener('input', () => { hidden.value=''; results.hidden=true; results.innerHTML=''; refresh(); });
    search.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); lookup(); } });
    row.querySelector('.pending-location-find').addEventListener('click', lookup);
    row.querySelector('.pending-location-qty').addEventListener('input', refresh);
    row.querySelector('.pending-remove-location').addEventListener('click', () => { row.remove(); refresh(); });
    return row;
  }

  function newBatchCard() {
    const card = document.createElement('article');
    card.className = 'pending-batch-card';
    card.dataset.fixed = '0'; card.dataset.allocated = '0';
    card.innerHTML = `<div class="pending-batch-head"><strong>New Batch</strong><button class="btn btn-ghost pending-remove-batch" type="button">Remove</button></div><div class="pending-batch-fields"><label><span>Batch Number *</span><input class="batch-code" type="text" maxlength="128"></label><label><span>Batch Qty *</span><input class="batch-qty" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" data-no-wheel="1"></label><label><span>MFG *</span><input class="batch-mfg" type="date" max="${escapeHtml(page.dataset.mfgMax || '')}"></label><label><span>EXP *</span><input class="batch-exp" type="date" min="${escapeHtml(page.dataset.expMin || '')}"></label></div><div class="pending-location-area"><div class="pending-location-title"><span>Location Allocation</span><button class="btn btn-ghost add-batch-location" type="button">＋ Add Location</button></div><div class="pending-location-columns" aria-hidden="true"><span>Location *</span><span>Qty *</span><span></span></div><div class="pending-location-rows"></div><div class="batch-location-counter"><span>Batch Remaining</span><strong class="batch-location-remaining">0</strong></div></div>`;
    batchBox.append(card);
    card.querySelectorAll('.batch-code,.batch-qty,.batch-mfg,.batch-exp').forEach(input => input.addEventListener('input', refresh));
    card.querySelector('.pending-remove-batch').addEventListener('click', () => { card.remove(); refresh(); });
    card.querySelector('.add-batch-location').addEventListener('click', () => { locationRow(card); refresh(); });
    locationRow(card);
    refresh();
  }

  function batchQty(card) {
    const fixed = card.dataset.fixed === '1';
    const value = fixed ? Number(card.dataset.batchQty || 0) : intValue(card.querySelector('.batch-qty')?.value);
    return Number.isFinite(value) && value > 0 ? value : 0;
  }
  function locationTotal(card) {
    return [...card.querySelectorAll('.pending-location-qty')].reduce((sum, el) => {
      const value = intValue(el.value); return sum + (Number.isFinite(value) && value > 0 ? value : 0);
    }, 0);
  }
  function refresh() {
    const cards = [...batchBox.querySelectorAll('.pending-batch-card')];
    const batchTotal = placementMode ? cards.reduce((sum, card) => sum + locationTotal(card), 0)
      : cards.reduce((sum, card) => sum + batchQty(card), 0);
    const remaining = goodQty - batchTotal;
    totalEl.textContent = money(batchTotal); remainingEl.textContent = money(remaining);
    remainingCard.classList.toggle('quantity-negative', remaining < 0);
    remainingEl.classList.toggle('quantity-negative-text', remaining < 0);
    cards.forEach(card => {
      if (card.dataset.allocated === '1') return;
      const rem = batchQty(card) - locationTotal(card);
      const el = card.querySelector('.batch-location-remaining');
      if (el) { el.textContent = money(rem); el.classList.toggle('quantity-negative-text', rem < 0); }
    });
  }
  function payload() {
    return [...batchBox.querySelectorAll('.pending-batch-card')].filter(card =>
      !placementMode || (card.dataset.allocated !== '1' && locationTotal(card) > 0)
    ).map(card => {
      const allocations = [...card.querySelectorAll('.pending-location-row')].map(row => ({
        location_id: row.querySelector('.pending-location-id').value,
        quantity: row.querySelector('.pending-location-qty').value,
      })).filter(row => row.location_id || String(row.quantity || '').trim());
      if (card.dataset.fixed === '1') return { batch_id: card.dataset.batchId, allocations };
      return {
        batch: card.querySelector('.batch-code').value,
        quantity: card.querySelector('.batch-qty').value,
        mfg_date: card.querySelector('.batch-mfg').value,
        exp_date: card.querySelector('.batch-exp').value,
        allocations,
      };
    });
  }
  function validate() {
    if (!warehouseFilter?.value) return 'Select a Warehouse.';
    const cards = [...batchBox.querySelectorAll('.pending-batch-card')];
    if (!cards.length) return 'Add at least one Batch.';
    const batchTotal = placementMode ? cards.reduce((sum, card) => sum + locationTotal(card), 0)
      : cards.reduce((sum, card) => sum + batchQty(card), 0);
    if (placementMode && (batchTotal <= 0 || batchTotal > goodQty)) return `Place a positive quantity not exceeding ${money(goodQty)} available units.`;
    if (!placementMode && batchTotal !== goodQty) return `Batch total must equal Good Qty ${money(goodQty)}. Remaining is ${money(goodQty - batchTotal)}.`;
    for (const [index, card] of cards.entries()) {
      if (placementMode && (card.dataset.allocated === '1' || locationTotal(card) === 0)) {
        const incomplete = [...card.querySelectorAll('.pending-location-row')].some(row =>
          row.querySelector('.pending-location-id')?.value || row.querySelector('.pending-location-search')?.value.trim() ||
          row.querySelector('.pending-location-qty')?.value.trim());
        if (incomplete) return `Batch ${index + 1}: finish or clear the incomplete Location row.`;
        continue;
      }
      const qty = batchQty(card);
      if (qty <= 0) return `Batch ${index + 1}: enter a valid positive Batch Qty.`;
      if (card.dataset.fixed !== '1') {
        const code = card.querySelector('.batch-code').value.trim();
        const mfg = card.querySelector('.batch-mfg').value;
        const exp = card.querySelector('.batch-exp').value;
        if (!code || !mfg || !exp) return `Batch ${index + 1}: Batch Number, MFG and EXP are required.`;
        if (exp <= mfg) return `Batch ${index + 1}: EXP must be later than MFG.`;
      }
      if (card.dataset.allocated === '1' || (placementMode && locationTotal(card) === 0)) continue;
      const rows = [...card.querySelectorAll('.pending-location-row')];
      if (!rows.length) return `Batch ${index + 1}: add at least one Location.`;
      const ids = [];
      for (const row of rows) {
        const id = row.querySelector('.pending-location-id').value;
        const q = intValue(row.querySelector('.pending-location-qty').value);
        if (!id || !Number.isFinite(q) || q <= 0) return `Batch ${index + 1}: every Location needs a valid positive Qty.`;
        ids.push(id);
      }
      if (new Set(ids).size !== ids.length) return `Batch ${index + 1}: the same Location cannot be selected twice.`;
      const locTotal = locationTotal(card);
      if (placementMode ? locTotal > qty : locTotal !== qty) return `Batch ${index + 1}: Location total ${money(locTotal)} exceeds or does not match allowed Batch Qty ${money(qty)}.`;
    }
    return '';
  }

  if (placementMode && warehouseFilter && placementWarehouseId) { warehouseFilter.value = placementWarehouseId; warehouseFilter.disabled = true; }

  warehouseFilter?.addEventListener('change', () => {
    document.querySelectorAll('.pending-location-id').forEach(el => { el.value = ''; });
    document.querySelectorAll('.pending-location-search').forEach(el => { el.value = ''; });
    document.querySelectorAll('.pending-location-results').forEach(el => { el.innerHTML = ''; el.hidden = true; });
    showError('');
    refresh();
  });

  freeLocationsOnly?.addEventListener('change', () => {
    document.querySelectorAll('.pending-location-id').forEach(el => { el.value = ''; });
    document.querySelectorAll('.pending-location-search').forEach(el => { el.value = ''; });
    document.querySelectorAll('.pending-location-results').forEach(el => { el.innerHTML = ''; el.hidden = true; });
    refresh();
  });

  addBatch?.addEventListener('click', newBatchCard);
  [...batchBox.querySelectorAll('.pending-batch-card')].forEach(card => {
    card.querySelector('.add-batch-location')?.addEventListener('click', () => { locationRow(card); refresh(); });
    if (card.dataset.allocated !== '1' && !card.querySelector('.pending-location-row')) locationRow(card);
  });
  confirm?.addEventListener('click', async () => {
    showError(''); const problem = validate(); if (problem) { showError(problem); return; }
    confirm.disabled = true;
    confirm.setAttribute('aria-busy', 'true');
    const originalLabel = confirm.textContent;
    confirm.textContent = 'Allocating…';
    try {
      const data = await fetchJson(page.dataset.submitUrl, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ warehouse_id: warehouseFilter?.value || '', batches: payload(), placement_token: placementToken, free_locations_only: Boolean(freeLocationsOnly?.checked) }) });
      window.erpPhase4.toast(data.message || 'Allocation completed.');
      window.location.href = data.redirect_url || '/inventory/pending-allocation';
    } catch (err) { showError(err.message || 'Unable to complete allocation.'); confirm.disabled = false; confirm.removeAttribute('aria-busy'); confirm.textContent = originalLabel; }
  });
  refresh();
})();
