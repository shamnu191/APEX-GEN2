(() => {
  const page = document.getElementById('pendingLineAllocationPage');
  if (!page || !window.erpPhase4) return;
  const { fetchJson, escapeHtml } = window.erpPhase4;
  const rawMaterial = page.dataset.rawMaterial === '1';
  const zero = 0n;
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
  // Exact nano-units for raw material quantities. IDs and submitted decimal
  // strings retain their original identities; floating-point rounding never
  // decides whether a fractional split exceeds the remaining stock.
  const intValue = value => {
    const input = String(value ?? '').trim();
    if (!rawMaterial) return /^\d{1,19}$/.test(input) ? BigInt(input) : null;
    if (!/^(?:\d{1,19}(?:\.\d{0,9})?|\.\d{1,9})$/.test(input)) return null;
    const [whole, fraction = ''] = input.split('.');
    return BigInt(whole || '0') * 1000000000n + BigInt(fraction.padEnd(9, '0'));
  };
  const valid = value => typeof value === 'bigint';
  const goodQty = intValue(page.dataset.goodQty || '0') || zero;
  const money = value => {
    if (!rawMaterial) return (value || zero).toLocaleString('en-US');
    const qty = value || 0n, negative = qty < 0n, absolute = negative ? -qty : qty;
    const fraction = String(absolute % 1000000000n).padStart(9, '0').replace(/0+$/, '');
    return `${negative ? '-' : ''}${(absolute / 1000000000n).toLocaleString('en-US')}${fraction ? '.' + fraction : ''}`;
  };

  const showError = message => { error.textContent = message; error.hidden = !message; };

  function locationRow(card) {
    const row = document.createElement('div');
    row.className = 'pending-location-row';
    row.innerHTML = `<div class="remote-field"><input class="pending-location-id" type="hidden"><input class="pending-location-search" type="search" autocomplete="off" placeholder="Search Location"><button class="btn btn-secondary pending-location-find" type="button">Search</button><div class="lookup-results pending-location-results" hidden></div></div><input class="pending-location-qty" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" data-no-wheel="1" placeholder="Quantity"><button class="btn btn-icon-danger pending-remove-location" type="button" aria-label="Remove location">×</button>`;
    card.querySelector('.pending-location-rows').append(row);
    if (rawMaterial) {
      const quantity = row.querySelector('.pending-location-qty');
      quantity.inputMode = 'decimal'; quantity.maxLength = 29;
      quantity.pattern = '(?:[0-9]{1,19}(?:[.][0-9]{0,9})?|[.][0-9]{1,9})';
    }
    const search = row.querySelector('.pending-location-search');
    const hidden = row.querySelector('.pending-location-id');
    const results = row.querySelector('.pending-location-results');
    row._locationPicker = window.ApexLocationPicker.attach({input:search, hidden, results,
      endpoint:page.dataset.locationLookupUrl, warehouseId:() => warehouseFilter?.value || '',
      warehouseElement:warehouseFilter, findButton:row.querySelector('.pending-location-find'),
      extraParams:() => ({free_only:freeLocationsOnly?.checked ? '1' : '0'}), onSelected:refresh});
    row.querySelector('.pending-location-qty').addEventListener('input', refresh);
    row.querySelector('.pending-remove-location').addEventListener('click', () => { row._locationPicker?.destroy(); row.remove(); refresh(); });
    return row;
  }

  function newBatchCard() {
    const card = document.createElement('article');
    card.className = 'pending-batch-card';
    card.dataset.fixed = '0'; card.dataset.allocated = '0';
    card.innerHTML = `<div class="pending-batch-head"><strong>New Batch</strong><button class="btn btn-ghost pending-remove-batch" type="button">Remove</button></div><div class="pending-batch-fields"><label><span>Batch Number *</span><input class="batch-code" type="text" maxlength="128"></label><label><span>Batch Quantity *</span><input class="batch-qty" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" data-no-wheel="1"></label><label><span>MFG *</span><input class="batch-mfg" type="date" max="${escapeHtml(page.dataset.mfgMax || '')}"></label><label><span>EXP *</span><input class="batch-exp" type="date" min="${escapeHtml(page.dataset.expMin || '')}"></label></div><div class="pending-location-area"><div class="pending-location-title"><span>Location Allocation</span><button class="btn btn-ghost add-batch-location" type="button">＋ Add Location</button></div><div class="pending-location-columns" aria-hidden="true"><span>Location *</span><span>Quantity *</span><span></span></div><div class="pending-location-rows"></div><div class="batch-location-counter"><span>Batch Remaining</span><strong class="batch-location-remaining">0</strong></div></div>`;
    batchBox.append(card);
    card.querySelectorAll('.batch-code,.batch-qty,.batch-mfg,.batch-exp').forEach(input => input.addEventListener('input', refresh));
    card.querySelector('.pending-remove-batch').addEventListener('click', () => { card.remove(); refresh(); });
    card.querySelector('.add-batch-location').addEventListener('click', () => { locationRow(card); refresh(); });
    locationRow(card);
    refresh();
  }

  function batchQty(card) {
    const fixed = card.dataset.fixed === '1';
    const value = intValue(fixed ? card.dataset.batchQty || '0' : card.querySelector('.batch-qty')?.value);
    return valid(value) && value > zero ? value : zero;
  }
  function locationTotal(card) {
    return [...card.querySelectorAll('.pending-location-qty')].reduce((sum, el) => {
      const value = intValue(el.value); return sum + (valid(value) && value > zero ? value : zero);
    }, zero);
  }
  function refresh() {
    const cards = [...batchBox.querySelectorAll('.pending-batch-card')];
    const batchTotal = placementMode ? cards.reduce((sum, card) => sum + locationTotal(card), zero)
      : cards.reduce((sum, card) => sum + batchQty(card), zero);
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
    const batchTotal = placementMode ? cards.reduce((sum, card) => sum + locationTotal(card), zero)
      : cards.reduce((sum, card) => sum + batchQty(card), zero);
    if (placementMode && (batchTotal <= 0 || batchTotal > goodQty)) return `Place a positive quantity not exceeding ${money(goodQty)} available units.`;
    if (!placementMode && batchTotal !== goodQty) return `Batch total must equal Good Quantity ${money(goodQty)}. Remaining is ${money(goodQty - batchTotal)}.`;
    for (const [index, card] of cards.entries()) {
      if (placementMode && (card.dataset.allocated === '1' || locationTotal(card) === zero)) {
        const incomplete = [...card.querySelectorAll('.pending-location-row')].some(row =>
          row.querySelector('.pending-location-id')?.value || row.querySelector('.pending-location-search')?.value.trim() ||
          row.querySelector('.pending-location-qty')?.value.trim());
        if (incomplete) return `Batch ${index + 1}: finish or clear the incomplete Location row.`;
        continue;
      }
      const qty = batchQty(card);
      if (qty <= 0) return `Batch ${index + 1}: enter a valid positive Batch Quantity.`;
      if (card.dataset.fixed !== '1') {
        const code = card.querySelector('.batch-code').value.trim();
        const mfg = card.querySelector('.batch-mfg').value;
        const exp = card.querySelector('.batch-exp').value;
        if (!code || !mfg || !exp) return `Batch ${index + 1}: Batch Number, MFG and EXP are required.`;
        if (exp <= mfg) return `Batch ${index + 1}: EXP must be later than MFG.`;
      }
      if (card.dataset.allocated === '1' || (placementMode && locationTotal(card) === zero)) continue;
      const rows = [...card.querySelectorAll('.pending-location-row')];
      if (!rows.length) return `Batch ${index + 1}: add at least one Location.`;
      const ids = [];
      for (const row of rows) {
        const id = row.querySelector('.pending-location-id').value;
        const q = intValue(row.querySelector('.pending-location-qty').value);
        if (!id || !valid(q) || q <= zero) return `Batch ${index + 1}: every Location needs a valid positive Quantity.`;
        ids.push(id);
      }
      if (new Set(ids).size !== ids.length) return `Batch ${index + 1}: the same Location cannot be selected twice.`;
      const locTotal = locationTotal(card);
      if (placementMode ? locTotal > qty : locTotal !== qty) return `Batch ${index + 1}: Location total ${money(locTotal)} exceeds or does not match allowed Batch Quantity ${money(qty)}.`;
    }
    return '';
  }

  if (placementMode && warehouseFilter && placementWarehouseId && [...warehouseFilter.options].some(o => o.value===placementWarehouseId)) { warehouseFilter.value = placementWarehouseId; warehouseFilter.disabled = true; }

  warehouseFilter?.addEventListener('change', () => {
    document.querySelectorAll('.pending-location-id').forEach(el => { el.value = ''; });
    document.querySelectorAll('.pending-location-search').forEach(el => { el.value = ''; });
    document.querySelectorAll('.pending-location-results').forEach(el => { el.innerHTML = ''; el.hidden = true; });
    showError('');
    refresh();
  });

  freeLocationsOnly?.addEventListener('change', () => {
    batchBox.querySelectorAll('.pending-location-row').forEach(row => row._locationPicker?.reset());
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
      window.location.href = data.redirect_url || '/life/inventory/pending-allocation';
    } catch (err) { showError(err.message || 'Unable to complete allocation.'); confirm.disabled = false; confirm.removeAttribute('aria-busy'); confirm.textContent = originalLabel; }
  });
  refresh();
})();
