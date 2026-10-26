/* PostgreSQL-backed, paginated preview. Only the visible page is held in the DOM. */
(() => {
  'use strict';
  const root = document.getElementById('openingWorkspace');
  if (!root) return;
  const $ = id => document.getElementById(id), admin = root.dataset.admin === '1';
  const base = root.dataset.root.replace(/\/$/, ''), csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const qty = value => value === null || value === undefined ? '—' : Number(value).toLocaleString();
  let batch = null, page = 1, pages = 1, shown = [], busy = false, searchPage = 1, searchPages = 1;
  let review = null, invoicePage = 1, invoicePages = 1, invoiceDirty = false;
  const dialog = $('openingReviewDialog');
  function message(text, failure = false, local = false) {
    const el = $(local ? 'openingReviewMessage' : 'openingMessage');
    el.textContent = text || ''; el.hidden = !text; el.className = `opening-message ${failure ? 'is-error' : 'is-success'}`;
  }
  async function api(path, options = {}) {
    const headers = {Accept:'application/json', ...(options.headers || {})};
    if (options.body && !(options.body instanceof FormData)) headers['Content-Type'] = 'application/json';
    if ((options.method || 'GET') !== 'GET') headers['X-CSRFToken'] = csrf;
    const response = await fetch(base + path, {credentials:'same-origin', cache:'no-store', ...options, headers});
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) throw new Error(data.error || 'Request failed. Reload batch status before retrying; do not assume a timed-out confirmation failed.');
    return data;
  }
  const post = (path, data) => api(path, {method:'POST', body:JSON.stringify(data || {})});
  async function task(fn, local = false) {
    if (busy) return;
    busy = true; root.setAttribute('aria-busy','true');
    const controls = [...root.querySelectorAll('button')].filter(x => !x.disabled);
    controls.forEach(x => x.disabled = true);
    try { await fn(); } catch (e) { message(e.message, true, local); }
    finally { busy = false; root.removeAttribute('aria-busy'); controls.forEach(x => x.disabled = false); syncControls(); }
  }
  function syncControls() {
    const committed = batch?.state === 'COMMITTED';
    $('openingConfirm').disabled = !batch || batch.state !== 'VALID';
    $('openingRevalidate').disabled = !batch || committed;
    $('openingPrev').disabled = page <= 1; $('openingNext').disabled = page >= pages;
    if (admin) {
      $('openingApplyPolicy').disabled = !batch || committed;
      $('openingFindPrev').disabled = searchPage <= 1; $('openingFindNext').disabled = searchPage >= searchPages;
      $('openingInvoicePrev').disabled = invoicePage <= 1; $('openingInvoiceNext').disabled = invoicePage >= invoicePages;
    }
  }
  function renderBatch(value) {
    batch = value; $('openingPreview').hidden = false;
    $('openingReference').textContent = value.reference;
    $('openingFilename').textContent = value.filename;
    $('openingBatchState').textContent = value.state;
    const labels = {total_rows:'Total rows',valid_rows:'Valid rows',invalid_rows:'Invalid rows',new_lines:'New order lines',unchanged_lines:'Unchanged / duplicate',reconciliation_rows:'Needs reconciliation',total_historical_invoiced_qty:'Historical invoiced quantity'};
    $('openingSummary').innerHTML = Object.entries(labels).map(([key,label]) => `<div><span>${esc(label)}</span><strong>${qty(value.summary[key] || 0)}</strong></div>`).join('');
    $('openingErrors').href = `${base}/batches/${encodeURIComponent(value.id)}/errors.csv`;
    $('openingCommitHelp').textContent = value.state === 'COMMITTED' ? 'Committed once. Reopening or retrying this batch will not import it again.' : value.state === 'VALID' ? 'All rows will be rechecked against locked current records before the single business commit.' : 'Resolve all invalid and reconciliation rows before confirming.';
    if (admin) { $('openingGlobalMode').value = value.existing_invoice_mode; $('openingGlobalAck').checked = value.acknowledge_commitments; $('openingGlobalReason').value = value.reconciliation_reason || ''; }
    syncControls();
  }
  async function listBatches() {
    const data = await api('/batches'), selected = batch?.id || $('openingBatches').value;
    $('openingBatches').innerHTML = '<option value="">Choose a saved preview</option>' + data.batches.map(b => `<option value="${esc(b.id)}">${esc(b.reference)} · ${esc(b.state)} · ${esc(b.filename)}</option>`).join('');
    $('openingBatches').value = selected;
  }
  async function loadPreview() {
    if (!batch) return;
    const params = new URLSearchParams({page:String(page),per_page:'50',status:$('openingStatus').value,q:$('openingSearch').value.trim()});
    const data = await api(`/batches/${encodeURIComponent(batch.id)}?${params}`);
    renderBatch(data.batch); shown = data.rows; page = data.page; pages = data.pages;
    $('openingRows').innerHTML = data.rows.map(r => `<tr><td>${qty(r.excel_row)}</td><td><strong>${esc(r.po_number)}</strong><small>Line ${esc(r.line_number)}</small></td><td>${esc(r.nupco_code)}<small>${esc(r.item_name)}</small></td><td>${qty(r.po_qty)}</td><td>${qty(r.imported_remaining_qty)}</td><td>${qty(r.historical_invoiced_qty)}</td><td>${qty(r.existing_effective_qty)}</td><td>${qty(r.projected_effective_qty)}</td><td>${qty(r.booked_qty)} / ${qty(r.on_hold_qty)}</td><td>${qty(r.current_remaining_qty)} / <strong>${qty(r.projected_remaining_qty)}</strong></td><td><strong>${esc(r.status)}</strong>${(r.errors || []).map(e => `<small>${esc(e.reason)}</small>`).join('')}</td>${admin ? `<td><button class="btn btn-row-action" data-review="${esc(r.id)}" type="button" ${batch.state === 'COMMITTED' ? 'disabled' : ''}>Review</button></td>` : ''}</tr>`).join('') || `<tr><td colspan="12">No rows match this filter.</td></tr>`;
    $('openingPageState').textContent = `Page ${page} of ${pages} · ${qty(data.total)} matching rows`;
    syncControls();
  }
  $('openingUpload').addEventListener('submit', e => {
    e.preventDefault(); const file = $('openingFile').files[0]; if (!file) return;
    task(async () => {
      if (file.size > 50 * 1024 * 1024) throw new Error('Maximum workbook size is 50 MB.');
      message('Validating the workbook and storing a paginated preview. No Order or Invoice quantities are committed yet.');
      const form = new FormData(); form.append('file',file);
      const data = await api('/preview',{method:'POST',body:form});
      batch = data.batch; page = 1; $('openingStatus').value = ''; $('openingSearch').value = '';
      await loadPreview(); await listBatches(); message('Preview saved. Review the totals and any blocking rows before confirmation.');
    });
  });
  $('openingBatches').addEventListener('change', () => { if (!$('openingBatches').value) return; task(async () => { batch = {id:$('openingBatches').value}; page=1; await loadPreview(); }); });
  $('openingReloadBatches').addEventListener('click', () => task(listBatches));
  $('openingApplyFilter').addEventListener('click', () => task(async () => { page=1; await loadPreview(); }));
  $('openingSearch').addEventListener('keydown', e => { if (e.key === 'Enter') {e.preventDefault(); $('openingApplyFilter').click();} });
  $('openingPrev').addEventListener('click', () => task(async () => { page--; await loadPreview(); }));
  $('openingNext').addEventListener('click', () => task(async () => { page++; await loadPreview(); }));
  $('openingRevalidate').addEventListener('click', () => task(async () => { await post(`/batches/${batch.id}/refresh`); await loadPreview(); message('Preview revalidated against the current database.'); }));
  $('openingConfirm').addEventListener('click', () => {
    if (!batch || batch.state !== 'VALID' || !window.confirm(`Confirm all valid rows in ${batch.reference}? The server will recheck current quantities and apply the entire import in one transaction.`)) return;
    task(async () => { const data = await post(`/batches/${batch.id}/confirm`,{version:batch.version}); renderBatch(data.batch); await loadPreview(); await listBatches(); message(`Import committed: ${qty(data.result.imported_lines)} new lines, ${qty(data.result.openings_created)} new openings. No fake invoices were created.`); });
  });
  if (admin) {
    $('openingApplyPolicy').addEventListener('click', () => task(async () => {
      await post(`/batches/${batch.id}/policy`,{existing_invoice_mode:$('openingGlobalMode').value,acknowledge_commitments:$('openingGlobalAck').checked,reason:$('openingGlobalReason').value});
      await loadPreview(); message('Admin classification saved and all rows revalidated. Per-row overrides remain independent.');
    }));
    $('openingRows').addEventListener('click', e => {
      const button = e.target.closest('[data-review]'); if (!button) return;
      const row = shown.find(r => r.id === button.dataset.review); if (!row) return;
      task(() => openReview('row',row));
    });
    async function openReview(kind, row) {
      review={kind,row}; invoicePage=1; invoiceDirty=false;
      $('openingReviewTitle').textContent = kind === 'row' ? `${row.po_number} / ${row.line_number} · Excel row ${row.excel_row}` : `${row.po} / ${row.line} · Existing opening`;
      $('openingRowPolicy').hidden = kind !== 'row'; $('openingCorrectionFields').hidden = kind === 'row'; $('openingSaveRow').hidden = kind !== 'row';
      $('openingRowReason').value = row.reconciliation_reason || '';
      if (kind === 'row') { $('openingRowMode').value = row.existing_invoice_mode || batch.existing_invoice_mode; $('openingRowAck').checked = row.acknowledge_commitments ?? batch.acknowledge_commitments; }
      else $('openingCorrectedRemaining').value = row.imported_remaining_qty;
      message('',false,true); dialog.showModal(); await loadInvoices();
    }
    async function loadInvoices() {
      const path = review.kind === 'row' ? `/batches/${batch.id}/rows/${review.row.id}/invoices` : `/openings/${review.row.id}/invoices`;
      const data = await api(`${path}?page=${invoicePage}&per_page=50`); invoicePages=data.pages; invoiceDirty=false;
      $('openingInvoiceRows').innerHTML = data.rows.map(r => {
        const disabled = r.status !== 'ACTIVE' || Number(r.matched_qty || 0) > 0;
        return `<tr><td>${esc(r.invoice_number)}</td><td>${esc(r.status)}</td><td>${qty(r.invoice_qty)}</td><td>${qty(r.matched_qty || 0)}</td><td><input data-match="${esc(r.id)}" inputmode="numeric" type="text" value="${esc(review.kind === 'row' ? r.selected_qty : '')}" placeholder="Matched Qty" ${disabled ? 'disabled' : ''}></td><td>${review.kind === 'opening' ? `<button data-reconcile="${esc(r.id)}" class="btn btn-row-action" type="button" ${disabled ? 'disabled' : ''}>Reconcile</button>` : ''}</td></tr>`;
      }).join('') || '<tr><td colspan="6">No real Invoice Lines for this PO Line.</td></tr>';
      $('openingInvoicePage').textContent=`Invoice page ${invoicePage} of ${invoicePages} · ${qty(data.total)} real lines`;
      syncControls();
    }
    $('openingInvoiceRows').addEventListener('input', () => {invoiceDirty=true;});
    for (const [id, delta] of [['openingInvoicePrev',-1],['openingInvoiceNext',1]]) $(id).addEventListener('click', () => task(async () => {
      if (invoiceDirty && review.kind === 'row') throw new Error('Save row reconciliation before moving to another invoice page.');
      invoicePage+=delta; await loadInvoices();
    },true));
    $('openingSaveRow').addEventListener('click', () => task(async () => {
      const selections = [...$('openingInvoiceRows').querySelectorAll('input[data-match]:not(:disabled)')].map(el => ({invoice_line_id:el.dataset.match,matched_qty:el.value.trim() || '0'}));
      await post(`/batches/${batch.id}/rows/${review.row.id}/policy`,{existing_invoice_mode:$('openingRowMode').value,acknowledge_commitments:$('openingRowAck').checked,reason:$('openingRowReason').value,selections});
      invoiceDirty=false; await loadPreview(); message('Row policy and this invoice page saved. The preview still requires final confirmation.',false,true);
    },true));
    async function findOpenings() {
      const params = new URLSearchParams({po:$('openingFindPo').value.trim(),line:$('openingFindLine').value.trim(),page:String(searchPage),per_page:'50'});
      const data = await api('/openings?'+params); searchPages=data.pages || 1;
      $('openingExistingRows').replaceChildren();
      for (const r of data.rows) {
        const tr=document.createElement('tr'); tr.innerHTML=`<td>${esc(r.po)} / ${esc(r.line)}</td><td>${qty(r.original_po_qty)}</td><td>${qty(r.imported_remaining_qty)}</td><td>${qty(r.historical_invoiced_qty)}</td><td>${qty(r.unmatched_qty)}</td><td>${qty(r.effective_invoiced_qty)}</td><td>${qty(r.live_remaining_qty)}</td><td><button class="btn btn-row-action" type="button">Review / Correct</button></td>`;
        tr.querySelector('button').addEventListener('click',()=>task(()=>openReview('opening',r))); $('openingExistingRows').append(tr);
        if (review?.kind === 'opening' && review.row.id === r.id) review.row=r;
      }
      if (!data.rows.length) $('openingExistingRows').innerHTML='<tr><td colspan="8">No historical openings match this exact PO / line.</td></tr>';
      $('openingFindPage').textContent=`Page ${searchPage} of ${searchPages}`; syncControls();
    }
    $('openingFind').addEventListener('submit',e=>{e.preventDefault();searchPage=1;task(findOpenings);});
    $('openingFindPrev').addEventListener('click',()=>task(async()=>{searchPage--;await findOpenings();}));
    $('openingFindNext').addEventListener('click',()=>task(async()=>{searchPage++;await findOpenings();}));
    $('openingCorrect').addEventListener('click',()=>{
      if (!window.confirm('Apply an audited correction to this opening snapshot? Existing Invoice Lines will not be edited.')) return;
      task(async()=>{await post(`/openings/${review.row.id}/correct`,{expected_version:review.row.version,remaining_qty:$('openingCorrectedRemaining').value,reason:$('openingRowReason').value});await findOpenings();await loadInvoices();message('Opening corrected after dependency validation.',false,true);},true);
    });
    $('openingInvoiceRows').addEventListener('click',e=>{
      const button=e.target.closest('[data-reconcile]'); if(!button)return;
      const input=button.closest('tr').querySelector('input[data-match]');
      if(!window.confirm('Confirm this real invoice quantity was already included in the historical opening?'))return;
      task(async()=>{await post(`/invoice-lines/${button.dataset.reconcile}/reconcile`,{matched_qty:input.value,reason:$('openingRowReason').value});await findOpenings();await loadInvoices();message('Real invoice overlap reconciled. No Invoice Lines were modified.',false,true);},true);
    });
  }
  syncControls(); task(listBatches);
})();
