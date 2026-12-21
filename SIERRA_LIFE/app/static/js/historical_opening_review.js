/* Existing Admin historical opening review, separated from the 0114 upload UI.
 * Uses the same authorized correction/reconciliation endpoints and audit rules.
 */
(() => {
  'use strict';
  const root = document.getElementById('businessOpeningReview');
  if (!root) return;
  const $ = id => document.getElementById(id);
  const base = root.dataset.root.replace(/\/$/, '');
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const dialog = $('openingReviewDialog');
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[char]));
  const qty = value => value === null || value === undefined ? '—' : /^-?\d+$/.test(String(value)) ? BigInt(String(value)).toLocaleString('en-US') : String(value);
  let busy = false, searchPage = 1, searchPages = 1, invoicePage = 1, invoicePages = 1, review = null;

  function message(text, error = false, local = false) {
    const el = $(local ? 'openingReviewMessage' : 'openingReviewSearchMessage');
    el.textContent = text || ''; el.hidden = !text; el.className = `opening-message ${error ? 'is-error' : 'is-success'}`;
  }
  function sync() {
    $('openingFindPrev').disabled = busy || searchPage <= 1; $('openingFindNext').disabled = busy || searchPage >= searchPages;
    $('openingInvoicePrev').disabled = busy || invoicePage <= 1; $('openingInvoiceNext').disabled = busy || invoicePage >= invoicePages;
    window.ApexPagination.enhance($('openingFindPrev').parentElement,{page:searchPage,pages:searchPages,label:$('openingFindPage').textContent||undefined,disabled:busy,onPageChange:target=>task(async()=>{searchPage=target;await findOpenings();})});
    window.ApexPagination.enhance($('openingInvoicePrev').parentElement,{page:invoicePage,pages:invoicePages,label:$('openingInvoicePage').textContent||undefined,disabled:busy,onPageChange:target=>task(async()=>{invoicePage=target;await loadInvoices();},true)});
    $('openingCorrect').disabled = busy || !review;
    root.querySelectorAll('button[data-reconcile], button[data-opening-review]').forEach(button => { button.disabled = busy || button.dataset.ineligible === '1'; });
    $('openingFind').querySelector('button').disabled = busy;
  }
  async function api(path, options = {}) {
    const headers = {Accept: 'application/json', ...(options.headers || {})};
    if (options.body) headers['Content-Type'] = 'application/json';
    if ((options.method || 'GET') !== 'GET') headers['X-CSRFToken'] = csrf;
    const response = await fetch(base + path, {credentials: 'same-origin', cache: 'no-store', ...options, headers});
    const data = await response.json().catch(() => null);
    if (!response.ok || !data?.ok) throw new Error(data?.error || 'Unable to complete the opening review request. Reload the current opening before retrying.');
    return data;
  }
  const post = (path, data) => api(path, {method: 'POST', body: JSON.stringify(data)});
  async function task(fn, local = false) {
    if (busy) return; busy = true; sync();
    try { await fn(); } catch (error) { message(error.message, true, local); }
    finally { busy = false; sync(); }
  }
  async function loadInvoices() {
    const data = await api(`/openings/${encodeURIComponent(review.id)}/invoices?page=${invoicePage}&per_page=50`);
    invoicePages = data.pages || 1; invoicePage = data.page || 1;
    $('openingInvoiceRows').innerHTML = (data.rows || []).map(row => {
      const disabled = row.status !== 'ACTIVE' || Number(row.matched_qty || 0) > 0;
      return `<tr><td>${esc(row.invoice_number)}</td><td>${esc(row.status)}</td><td>${esc(qty(row.invoice_qty))}</td><td>${esc(qty(row.matched_qty || 0))}</td><td><input data-match="${esc(row.id)}" aria-label="Quantity included in opening for invoice ${esc(row.invoice_number)}" inputmode="numeric" type="text" placeholder="Matched Quantity" ${disabled ? 'disabled' : ''}></td><td><button data-reconcile="${esc(row.id)}" data-ineligible="${disabled ? '1' : '0'}" class="btn btn-row-action" type="button" ${disabled ? 'disabled' : ''}>Reconcile</button></td></tr>`;
    }).join('') || '<tr><td colspan="6">No real Invoice Lines for this PO Line.</td></tr>';
    $('openingInvoicePage').textContent = `Invoice page ${invoicePage} of ${invoicePages} · ${qty(data.total)} real lines`;
    sync();
  }
  async function openReview(row) {
    review = row; invoicePage = 1;
    $('openingReviewTitle').textContent = `${row.po} / ${row.line} · Existing opening`;
    $('openingCorrectedRemaining').value = row.imported_remaining_qty;
    $('openingCorrectionAck').checked = false; $('openingRowReason').value = '';
    message('', false, true); dialog.showModal(); await loadInvoices();
  }
  let appliedOpening=null;
  async function findOpenings() {
    if(!appliedOpening)return;
    const params = new URLSearchParams({...appliedOpening, page: String(searchPage), per_page: '50'});
    const data = await api('/openings?' + params); searchPages = data.pages || 1; searchPage = data.page || 1;
    $('openingExistingRows').replaceChildren();
    for (const row of data.rows || []) {
      const tr = document.createElement('tr');
      tr.innerHTML = `<td>${esc(row.po)} / ${esc(row.line)}</td><td>${esc(qty(row.original_po_qty))}</td><td>${esc(qty(row.imported_remaining_qty))}</td><td>${esc(qty(row.historical_invoiced_qty))}</td><td>${esc(qty(row.unmatched_qty))}</td><td>${esc(qty(row.effective_invoiced_qty))}</td><td>${esc(qty(row.live_remaining_qty))}</td><td><button class="btn btn-row-action" data-opening-review type="button">Review / Correct</button></td>`;
      tr.querySelector('button').addEventListener('click', () => task(() => openReview(row)));
      $('openingExistingRows').append(tr);
      if (review?.id === row.id) review = row;
    }
    if (!data.rows?.length) $('openingExistingRows').innerHTML = '<tr><td colspan="8">No historical openings match this exact PO / line.</td></tr>';
    $('openingFindPage').textContent = `Page ${searchPage} of ${searchPages}`; sync();
  }
  $('openingBusinessReviewToggle').addEventListener('click', () => {
    $('openingBusinessReview').hidden = !$('openingBusinessReview').hidden;
    $('openingBusinessReviewToggle').setAttribute('aria-expanded', String(!$('openingBusinessReview').hidden));
  });
  $('openingFind').addEventListener('submit', event => { event.preventDefault(); appliedOpening={po:$('openingFindPo').value.trim(),line:$('openingFindLine').value.trim()}; searchPage = 1; task(findOpenings); });
  for (const [id, delta] of [['openingFindPrev', -1], ['openingFindNext', 1]]) $(id).addEventListener('click', () => task(async () => { searchPage += delta; await findOpenings(); }));
  for (const [id, delta] of [['openingInvoicePrev', -1], ['openingInvoiceNext', 1]]) $(id).addEventListener('click', () => task(async () => { invoicePage += delta; await loadInvoices(); }, true));
  $('openingCorrect').addEventListener('click', async () => {
    if (!review || !(await window.erpConfirm({title:"Apply Correction",message:'Apply an audited correction to this opening snapshot? Existing Invoice Lines will not be edited.',confirmText:"Apply Correction"}))) return;
    task(async () => {
      await post(`/openings/${encodeURIComponent(review.id)}/correct`, {expected_version: review.version, remaining_qty: $('openingCorrectedRemaining').value,
        reason: $('openingRowReason').value, acknowledge_commitments: $('openingCorrectionAck').checked});
      await findOpenings(); await loadInvoices(); message('Opening corrected after dependency validation.', false, true);
    }, true);
  });
  $('openingInvoiceRows').addEventListener('click', async event => {
    const button = event.target.closest('[data-reconcile]'); if (!button || button.disabled) return;
    const input = button.closest('tr').querySelector('input[data-match]');
    if (!(await window.erpConfirm({title:"Confirm Inclusion",message:'Confirm this real invoice quantity was already included in the historical opening?',confirmText:"Confirm Inclusion"}))) return;
    task(async () => {
      await post(`/invoice-lines/${encodeURIComponent(button.dataset.reconcile)}/reconcile`, {matched_qty: input.value, reason: $('openingRowReason').value});
      await findOpenings(); await loadInvoices(); message('Real invoice overlap reconciled. No Invoice Lines were modified.', false, true);
    }, true);
  });
  sync();
})();
