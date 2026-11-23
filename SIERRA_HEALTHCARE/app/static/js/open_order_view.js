/* One read-only Open Orders renderer; quantities arrive as exact server strings. */
(() => {
  'use strict';
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const qty=v=>/^-?\d+$/.test(String(v))?BigInt(v).toLocaleString():'Awaiting response';
  const metrics=view=>`<div class="open-order-metrics">${[['confirmed','Supplier Confirmed Quantity'],['dispatched','Dispatched Quantity'],['remaining','Remaining to Dispatch']].map(([key,label])=>`<div><small>${label}</small><strong>${qty(view?.totals?.[key])}</strong></div>`).join('')}</div>`;
  const items=view=>`<section class="open-order-lines"><h3>Confirmed order lines</h3><div class="table-wrap"><table class="erp-table open-order-table"><thead><tr><th>PO Line</th><th>Item</th><th class="number-cell">Supplier Confirmed</th><th class="number-cell">Dispatched</th><th class="number-cell">Remaining to Dispatch</th></tr></thead><tbody>${(view?.lines||[]).map(line=>`<tr><td class="mono">${esc(line.po_line||line.line_number||'—')}</td><td><strong class="supplier-item-inline">${esc(line.item_name)} - ${esc(line.item_code)}</strong>${line.comments_text?`<details><summary>Product comments</summary><p class="proc-po-comment-text">${esc(line.comments_text)}</p></details>`:''}</td>${['confirmed','dispatched','remaining'].map(key=>`<td class="number-cell">${qty(line[key])}</td>`).join('')}</tr>`).join('')||'<tr><td colspan="5">No item lines.</td></tr>'}</tbody></table></div>${view?.receipt_note?`<p class="muted small">${esc(view.receipt_note)}</p>`:''}</section>`;
  window.ApexOpenOrderView={metrics,items,qty};
})();
