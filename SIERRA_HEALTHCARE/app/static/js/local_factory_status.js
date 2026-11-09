(() => {
  'use strict';
  const states = new WeakMap();
  const node = (tag, className, text) => {
    const result = document.createElement(tag);
    if (className) result.className = className;
    if (text !== undefined && text !== null) result.textContent = String(text);
    return result;
  };
  const qty = (value) => {
    const raw = String(value ?? 0);
    if (!/^-?\d+(?:\.\d+)?$/.test(raw)) return raw;
    const [whole, fraction] = raw.split('.');
    return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (fraction === undefined ? '' : '.' + fraction);
  };
  const date = (value) => window.erpPhase4?.dateOnly(value) || String(value || '—');
  const localUrl = (value) => {
    if (!value) return null;
    try {
      const url = new URL(String(value), window.location.href);
      return url.origin === window.location.origin && /^https?:$/.test(url.protocol) ? url : null;
    } catch (_) { return null; }
  };
  const detail = (label, value) => {
    const box = node('div', 'system-detail');
    box.append(node('span', '', label), node('strong', '', value));
    return box;
  };
  const heading = (title, help) => {
    const box = node('div', 'detail-section-heading');
    const copy = node('div');
    copy.append(node('strong', '', title), node('small', '', help));
    box.append(copy);
    return box;
  };
  const table = (headings, className) => {
    const wrap = node('div', 'table-wrap local-factory-table-wrap');
    wrap.tabIndex = 0;
    const result = node('table', 'erp-table ' + className);
    const head = node('thead'), row = node('tr'), body = node('tbody');
    headings.forEach(text => row.append(node('th', '', text)));
    head.append(row); result.append(head, body); wrap.append(result);
    return {wrap, body};
  };
  const readOnlyReview = (payload) => {
    const review = payload.factory_review || {};
    const section = node('section', 'detail-section local-factory-review');
    section.append(heading('Factory Documents', 'Issued Purchase Order document and correction remarks'));
    const grid = node('div', 'system-detail-grid local-factory-review-grid');
    // The Order Details section owns the one authoritative current PO status.
    if (payload.document_version != null) grid.append(detail('Current PO Version', payload.document_version));
    const issued = payload.issued_version ?? review.document_version;
    if (issued) grid.append(detail('Issued PO Version', issued));
    section.append(grid);
    if (review.needs_internal_resend) {
      section.append(node('p', 'stock-empty-note', 'PO changes are awaiting internal resend. The issued PDF and previous Factory response remain available.'));
    }
    if (review.remarks) {
      const remarks = node('div', 'local-factory-remarks');
      const previous = !['REJECTED', 'EDIT_REQUESTED'].includes(review.review_status) ||
        (review.remarks_version && String(review.remarks_version) !== String(review.document_version));
      remarks.append(node('strong', '', `${previous ? 'Previous Factory Remarks' : 'Factory Remarks'}${review.remarks_version ? ' · PO Version ' + review.remarks_version : ''}`));
      remarks.append(node('p', '', review.remarks)); section.append(remarks);
    }
    const pdf = localUrl(payload.internal_pdf_url);
    if (pdf) {
      const actions = node('div', 'form-actions local-factory-document-actions');
      const view = node('a', 'btn btn-row-action', 'View Issued PO PDF');
      view.href = pdf.href; view.target = '_blank'; view.rel = 'noopener';
      pdf.searchParams.set('download', '1');
      const download = node('a', 'btn btn-ghost', 'Download PDF');
      download.href = pdf.href;
      actions.append(view, download); section.append(actions);
    } else {
      section.append(node('p', 'muted-text', 'The issued PO PDF will be available after the order is sent to Factory.'));
    }
    return section;
  };
  const dispatchCard = (row) => {
    const card = node('article', 'local-factory-dispatch-card');
    card.dataset.localDispatchId = String(row.id ?? '');
    const head = node('div', 'local-factory-dispatch-heading');
    const ref = node('div');
    ref.append(node('strong', 'mono', row.dispatch_ref || 'Dispatch'), node('small', '', date(row.dispatch_date || row.date)));
    head.append(ref, node('span', 'status-badge', row.status_label || 'Dispatched'));
    const metrics = node('div', 'system-detail-grid local-factory-dispatch-metrics');
    [['Dispatched Qty', row.quantity_exact ?? row.quantity], ['Received Qty', row.received_qty_exact ?? row.received_qty], ['Good Qty', row.good_qty_exact ?? row.good_qty], ['Remaining to Receive', row.remaining_qty_exact ?? row.remaining_qty]]
      .forEach(([label, value]) => metrics.append(detail(label, qty(value))));
    card.append(head, metrics);
    const lines = row.lines || [];
    if (lines.length) {
      const details = node('details', 'local-factory-dispatch-lines');
      details.append(node('summary', '', `${row.line_count ?? lines.length} Item${Number(row.line_count ?? lines.length) === 1 ? '' : 's'} · View Lines`));
      const lineTable = table(['PO Line', 'Item', 'Dispatched Qty', 'Received Qty', 'Remaining to Receive'], 'local-factory-lines-table');
      lines.forEach(line => {
        const tr = node('tr'), product = node('td', 'local-factory-item');
        product.append(node('strong', '', line.item_name || '—'), node('small', 'mono', [line.item_code, line.nupco_code].filter(Boolean).join(' · ')));
        tr.append(node('td', 'mono', line.po_line || '—'), product, node('td', 'quantity-cell', qty(line.quantity_exact ?? line.quantity)),
          node('td', 'quantity-cell', qty(line.received_qty_exact ?? line.received_qty)), node('td', 'quantity-cell', qty(line.remaining_qty_exact ?? line.remaining_qty)));
        lineTable.body.append(tr);
      });
      details.append(lineTable.wrap); card.append(details);
    }
    if (row.remarks) card.append(node('p', 'local-factory-dispatch-remarks', row.remarks));
    return card;
  };
  const resolve = (target) => typeof target === 'string' ? document.querySelector(target) : target;
  const clear = (target) => {
    target = resolve(target);
    if (!target) return;
    states.get(target)?.controller?.abort();
    states.delete(target); target.replaceChildren(); target.onclick = null; target.hidden = true;
  };
  const render = (payload, target, options = {}) => {
    target = resolve(target);
    if (!target) return;
    clear(target);
    const rows = payload?.local_dispatches || [];
    if (!payload || (!payload.internal_factory && !rows.length)) return;
    const state = {controller: null}; states.set(target, state);
    target.classList.add('apex-local-factory-status'); target.hidden = false;
    if (payload.internal_factory && options.showReview !== false) target.append(readOnlyReview(payload));
    const section = node('section', 'detail-section local-factory-dispatches');
    section.append(heading('Local Dispatch & Receiving', 'Actual Dispatch records and Warehouse Receiving quantities'));
    const issue = node('div', 'modal-error'); issue.hidden = true; issue.setAttribute('role', 'alert');
    const list = node('div', 'local-factory-dispatch-list');
    if (rows.length) rows.forEach(row => list.append(dispatchCard(row)));
    else list.append(node('div', 'stock-empty-note', 'No local Dispatch has been recorded yet.'));
    section.append(issue, list);
    const pagination = payload.local_dispatch_pagination || {};
    const page = Number(pagination.page || 1), pages = Math.max(1, Number(pagination.pages || 1));
    const nav = node('nav', 'local-factory-pagination'); nav.setAttribute('aria-label', 'Local Dispatch pages');
    nav.append(node('span', 'muted-text', `Page ${page} of ${pages} · ${pagination.total ?? rows.length} Dispatches`));
    const controls = node('div', 'local-factory-pagination-actions');
    const url = localUrl(payload.local_dispatch_status_url);
    [['Previous', page - 1, !pagination.has_prev], ['Next', page + 1, !pagination.has_next]].forEach(([label, next, disabled]) => {
      const button = node('button', 'btn btn-ghost', label); button.type = 'button';
      button.dataset.localDispatchPage = String(next); button.disabled = disabled || !url;
      controls.append(button);
    });
    nav.append(controls); section.append(nav); target.append(section);
    target.onclick = async (event) => {
      const button = event.target.closest('button[data-local-dispatch-page]');
      if (!button || !target.contains(button) || button.disabled || !url) return;
      const next = Number(button.dataset.localDispatchPage);
      if (!Number.isInteger(next) || next < 1 || next > pages) return;
      const requestUrl = new URL(url.href); requestUrl.searchParams.set('dispatch_page', String(next));
      const controller = new AbortController(); state.controller?.abort(); state.controller = controller;
      issue.hidden = true; section.setAttribute('aria-busy', 'true');
      controls.querySelectorAll('button').forEach(control => { control.disabled = true; });
      try {
        const result = await window.erpPhase4.fetchJson(requestUrl.href, {signal: controller.signal});
        if (states.get(target) !== state) return;
        const fresh = result.status || result.po;
        if (!fresh) throw new Error('The order status could not be loaded.');
        render(fresh, target, options);
      } catch (error) {
        if (error.name === 'AbortError' || states.get(target) !== state) return;
        issue.textContent = error.message; issue.hidden = false;
        controls.querySelectorAll('button').forEach(control => {
          control.disabled = Number(control.dataset.localDispatchPage) < 1 || Number(control.dataset.localDispatchPage) > pages;
        });
      } finally { section.removeAttribute('aria-busy'); }
    };
  };
  window.apexLocalFactoryStatus = {render, clear, formatQuantity: qty};
})();
