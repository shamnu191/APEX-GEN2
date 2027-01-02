/* Presentation for the single existing Sales PO line dialog. No list lookups. */
(() => {
  'use strict';
  const modal = document.getElementById('opsDetailModal');
  if (!modal) return;
  const byId = id => modal.querySelector('#' + id);
  const text = (id, value) => { const node = byId(id); if (node) node.textContent = value ?? ''; };
  const element = (tag, value, className) => {
    const node = document.createElement(tag);
    if (value != null) node.textContent = value;
    if (className) node.className = className;
    return node;
  };
  const icon = name => {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg'), path = document.createElementNS(ns, 'use');
    svg.setAttribute('class', 'opd-icon');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    path.setAttribute('href', '#opd-icon-' + name);
    svg.append(path);
    return svg;
  };
  const amount = new Intl.NumberFormat('en-US', {maximumFractionDigits: 6});
  const money = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 3 });
  const date = value => window.ApexDates.format(String(value || '').slice(0,10)) || '—';
  const badgeStyles = {
    'No GR / POD':['amber','wait'], 'POD Received':['blue','pod'], 'GR Received':['green','check'],
    'Approved':['blue','approved'], 'Delivered':['green','check'], 'Not Delivered':['red','failure'],
    'Rejected':['red','rejected'], 'Cancelled':['grey','minus'], 'Returned':['violet','history'],
    'Partially Delivered':['blue','truck'], 'New':['blue','receipt'], 'Review':['amber','warning'],
    'Fulfillment Review':['amber','warning'], 'Awaiting Delivery':['amber','wait']
  };
  function badge(label) {
    const [tone, glyph] = badgeStyles[label] || ['grey','wait'];
    const node = element('span', null, 'opd-pill opd-' + tone);
    node.append(icon(glyph), element('span', label));
    return node;
  }
  function reference(row, secondary = false) {
    // Exact workspace detail routes open beside the live PO. The source tab,
    // open line, scroll position and any protected draft remain untouched.
    const node = element(row.url ? 'a' : 'span', row.reference || '—', secondary ? 'opd-subref' : 'opd-link');
    if (row.url) {
      node.href = row.url;
      node.target = '_blank';
      node.rel = 'noopener';
      node.title = 'Open ' + row.reference + ' in a new tab';
      if (!secondary) node.append(icon('arrow'));
    }
    return node;
  }
  function history(kind, rows) {
    const invoices = kind === 'invoices', body = byId('opd-' + kind + '-rows');
    const count = byId('opd-' + kind + '-count');
    const fragment = document.createDocumentFragment();
    count.hidden = !rows;
    count.textContent = rows ? amount.format(rows.length) : '';
    if (!rows?.length) {
      const tr = element('tr'), cell = element('td', !rows ? 'Access restricted' :
        invoices ? 'No invoices for this line' : 'No ASNs or bookings for this line', 'opd-empty');
      cell.colSpan = 4;
      tr.append(cell);
      fragment.append(tr);
    }
    for (const row of rows || []) {
      const tr = element('tr'), identity = element('td'), status = element('td');
      identity.append(reference(row));
      if (invoices) {
        for (const source of row.asns) identity.append(reference(source, true));
        const label = {NO:'No GR / POD',POD:'POD Received',GR:'GR Received',REVIEW:'Review'}[row.gr];
        status.append(badge(label || 'Review'));
        if (row.gr_number) {
          const number = String(row.gr_number);
          status.append(element('small', /^GR[\s-]/i.test(number) ? number : 'GR ' + number));
        }
      } else {
        status.append(badge(row.status));
      }
      tr.append(identity, element('td',date(row.date)),element('td',amount.format(row.qty)),status);
      fragment.append(tr);
    }
    body.replaceChildren(fragment);
    body.closest('.opd-grid-scroll').scrollTop = 0;
  }
  const tabs = [...modal.querySelectorAll('[data-opd-tab]')];
  const panels = modal.querySelectorAll('[role="tabpanel"]');
  const view = modal.querySelector('.opd-scroll');
  let active = 'details', source = null;
  function cancel() {
    source?.controller.abort();
    source = null;
  }
  function notice(key, message, retry = false) {
    const body = byId('opd-' + key + '-rows');
    const tr = element('tr'), cell = element('td',message,'opd-empty');
    cell.colSpan = body.closest('table').tHead.rows[0].cells.length;
    if (retry) {
      const button = element('button','Retry','btn btn-secondary btn-small');
      button.type = 'button';
      button.addEventListener('click', () => select(key));
      cell.append(' ',button);
    }
    tr.append(cell);
    body.replaceChildren(tr);
  }
  function sus(rows, visible) {
    const body = byId('opd-sus-rows'), count = byId('opd-sus-count');
    count.hidden = !rows;
    count.textContent = rows ? amount.format(rows.length) : '';
    body.closest('table').tHead.rows[0].lastElementChild.hidden = !visible;
    if (!rows?.length) return notice('sus', rows ? 'No invoices for this line' : 'Access restricted');
    const fragment = document.createDocumentFragment();
    for (const row of rows) {
      const tr = element('tr'), number = element('td');
      number.append(reference(row));
      tr.append(number,element('td',amount.format(row.qty)),element('td',row.gr_number || '—'),
        element('td',row.sus || '—'));
      if (visible) tr.append(element('td',[row.currency,row.value].filter(Boolean).join(' ') || '—'));
      fragment.append(tr);
    }
    body.replaceChildren(fragment);
    body.closest('.opd-grid-scroll').scrollTop = 0;
  }
  async function load(key) {
    const context = source, invoices = key === 'invoices';
    if (!context || context.loaded.has(key)) return;
    context.loaded.add(key);
    const keys = invoices ? ['invoices','sus'] : ['bookings'];
    const url = new URL(context.url,location.href);
    url.searchParams.set('history',key);
    for (const tab of keys) notice(tab,'Loading…');
    try {
      const response = await fetch(url,{headers:{Accept:'application/json'},cache:'no-store',
        credentials:'same-origin',signal:context.controller.signal});
      const result = await response.json();
      if (source !== context) return;
      const data = result.documents;
      if (!response.ok || !result.ok || String(result.line_id)!==context.id || !data || !(key in data))
        throw new Error();
      history(key, data[key]);
      if (invoices) {
        sus(data.invoices,data.financial_visible);
        byId('opd-gr').hidden = !data.invoices;
        text('opd-received', data.invoices ? data.received + ' of ' + data.invoices.length : '');
      } else {
        byId('opd-fail').hidden = !data.bookings;
        text('opd-failed', data.bookings ? data.failed + ' failed' : '');
        byId('opd-fail').classList.toggle('opd-none', !data.failed);
      }
    } catch (error) {
      if (source!==context || error.name==='AbortError') return;
      context.loaded.delete(key);
      for (const tab of keys) notice(tab,'Could not load this history.',true);
    }
  }
  function select(key) {
    if (source) source.positions[active]=view.scrollTop;
    active=key;
    for (const tab of tabs) {
      const selected=tab.dataset.opdTab===key;
      tab.setAttribute('aria-selected',String(selected));
      tab.tabIndex=selected ? 0 : -1;
    }
    for (const panel of panels) panel.hidden=panel.id!=='opd-panel-'+key;
    view.scrollTop=source?.positions[key] || 0;
    if (key!=='details') void load(key==='sus'?'invoices':key);
  }
  function connect(url,id,key='details') {
    cancel();
    for (const node of modal.querySelectorAll('.opd-counter,.opd-count')) node.hidden=true;
    for (const body of modal.querySelectorAll('.opd-grid tbody')) body.replaceChildren();
    source={url,id:String(id),controller:new AbortController(),loaded:new Set(),positions:{}};
    modal.querySelector('.opd-footer').hidden=false;
    select(key);
  }
  function invalidate() {
    if (source) connect(source.url,source.id,active);
  }
  tabs.forEach((tab,i)=>{
    tab.addEventListener('click',()=>select(tab.dataset.opdTab));
    tab.addEventListener('keydown', event=>{
      const index={ArrowRight:(i+1)%tabs.length,ArrowLeft:(i+tabs.length-1)%tabs.length,Home:0,End:tabs.length-1}[event.key];
      if (index==null) return;
      event.preventDefault();
      tabs[index].focus();
      tabs[index].click();
    });
  });
  function summary(section, pairs) {
    const host = byId('opd-' + section + '-summary');
    if (!host) return;
    host.replaceChildren();
    for (const [label, value] of pairs) {
      const pair = element('span');
      const content = value === '' || value == null ? '—' : String(value);
      if (label) pair.append(element('span', label));
      pair.append(element('b', content));
      pair.title = (label ? label + ' ' : '') + content;
      host.append(pair);
    }
  }
  function stock(value) {
    text('opsDetailStockStatus', value === 'Available' ? 'Stock available' : value || '—');
    byId('opd-stock').classList.toggle('opd-positive', value === 'Available');
  }
  function line(row) {
    text('opsDetailTitle', 'Sales PO ' + (row.po_number || '—'));
    text('opd-line', 'Line ' + (row.line_number ?? '—'));
    text('opd-id', 'ID ' + row.id);
    text('opd-product', row.product_name || row.product_description || row.item_code);
    text('opd-facility', row.facility_name || row.hospital);
    const status = row.is_active === false ? 'Inactive' :
      row.po_status && row.po_status !== 'Active' ? row.po_status : row.line_status;
    text('opd-status', status);
    byId('opd-status').hidden = !status;
    byId('opd-status').classList.toggle('opd-positive', status === 'Active');
    for (const id of ['opd-product', 'opd-facility','opsDetailTitle','opd-line']) {
      byId(id).title = byId(id).textContent;
    }
    stock(row.stock_status);
    modal.querySelectorAll('[data-opd-unit]').forEach(unit => {
      unit.textContent = unit.title = row.stock_unit || '';
    });
    const poType = [row.po_type, row.marketplace_asn_po ? '(ASN invoicing)' : ''].filter(Boolean).join(' ');
    summary('order', [['PO type',poType], ['Delivery',row.delivery_mode || row.delivery_location], ['Schedule',date(row.schedule_date)]]);
    const productInfo = [['NUPCO',row.nupco_code], ['Item code',row.item_code], ['Item type',row.item_type]];
    if (row.eligible_stock_qty != null) {
      productInfo.push(['Available', BigInt(row.eligible_stock_qty).toLocaleString() + ' ' + (row.stock_unit || '')]);
      if (row.other_stock_units) productInfo.push(['Excluded','Same-name stock in other units']);
    }
    summary('product-info',productInfo);
    const price = value => value == null || value === '' ? '—' :
      [row.currency,money.format(value)].filter(Boolean).join(' ');
    summary('pricing', [['Unit price',price(row.price_wo_vat)], ['VAT',row.vat_rate == null ? null : row.vat_rate + '%'], ['Total incl. VAT',price(row.total_price)]]);
    const doe = row.doe_details;
    const count = doe?.entries?.length || 0;
    summary('doe-info', count ? [['Records',count], ['Posted qty',amount.format(doe.summary.doe_qty)],
      ...(doe.financial_visible ? [['Value',price(doe.summary.doe_value)]] : [])] : [['','No DOE records for this line']]);
    summary('management', [['Supervisor',row.supervisor], ['MedRep',row.med_rep], ['Remarks',row.remarks]]);
  }
  function reset() {
    cancel();
    select("details");
    modal.querySelector('.opd-scroll').scrollTop = 0;
    modal.querySelectorAll('.opd-section').forEach(section => {section.open = false;});
    modal.querySelector('.opd-footer').hidden = true;
    const edit = modal.querySelector('.opd-enable');
    if (edit) edit.hidden = true;
    text('opsDetailTitle','Sales PO');
    for (const id of ['opd-line','opd-product','opd-facility','opd-status']) {
      text(id, '');
      byId(id).removeAttribute('title');
    }
    byId('opsDetailTitle').removeAttribute('title');
    byId('opd-status').hidden = true;
    for (const body of modal.querySelectorAll('.opd-grid tbody')) body.replaceChildren();
  }
  modal.querySelectorAll('.opd-section').forEach(section => {
    section.addEventListener('toggle', () => {
      if (!section.open || !modal.classList.contains('open')) return;
      const view = modal.querySelector('.opd-scroll');
      const bottom = view.getBoundingClientRect().bottom;
      const rect = section.getBoundingClientRect();
      const top = view.getBoundingClientRect().top + modal.querySelector('.opd-pinned').offsetHeight + 4;
      if (rect.bottom > bottom || rect.top < top) {
        view.scrollTop += Math.min(rect.top - top, rect.bottom - bottom + 12);
      }
    });
  });
  window.OpsLinePopup = {reset, line, stock, connect, cancel, invalidate, showDetails:()=>select('details')};
})();
