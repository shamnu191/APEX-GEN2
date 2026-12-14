/* Customer-owned controls on the signed supplier projection. All navigation,
   custom fields, filters and the original PO remain in their Aurora hosts. */
(() => {
  'use strict';
  if (window.apexFactoryDelivery) return;
  window.apexFactoryDelivery = true;
  const selector = '[data-factory-refresh]';
  const tr = (root, en, ar) => root.dir === 'rtl' ? ar : en;
  const options = {credentials:'same-origin', cache:'no-store', redirect:'error', erpSkipLoading:true};
  const headers = {Accept:'application/json'};
  const pending = new WeakMap(), warehouseSearches = new WeakMap();
  const control = (root, id) => root.querySelector('#' + CSS.escape(id));
  const message = (root, text, ok=false) => {
    const output = root.querySelector('[data-factory-message]');
    output.toggleAttribute('data-ok', ok);
    output.textContent = text;
  };

  function expand(root, button, expanded) {
    const target = control(root, button.getAttribute('aria-controls'));
    if (target) {
      const select = expanded && target.querySelector('select[name=warehouse_id]');
      if (select && select.options.length===1) {
        const options = root.querySelector('[data-warehouse-options]');
        if (options) select.append(options.content.cloneNode(true));
      }
      target.hidden = !expanded;
      button.setAttribute('aria-expanded', String(expanded));
    }
  }

  function restoreDraft(form, replacement) {
    if (!replacement || form.elements.digest?.value !== replacement.elements.digest?.value) return;
    for (const input of form.querySelectorAll('select,input:not([type=hidden])')) {
      const fresh = control(replacement, input.id);
      if (!fresh) continue;
      if (fresh.tagName === 'SELECT') {
        fresh.replaceChildren(...[...input.options].map(o => new Option(o.text,o.value)));
      }
      fresh.value = input.value;
    }
    // Reusing a draft after a lost response must retain its idempotency key.
    if (form.elements.request_key) replacement.elements.request_key.value = form.elements.request_key.value;
    replacement.dataset.dirty = '1';
  }

  function update(root, html, submitted) {
    if (!root.isConnected) return null;
    const fragment = document.createElement('template');
    fragment.innerHTML = html;
    const fresh = fragment.content.querySelector(selector);
    if (!fresh) return null;
    if (root.id.startsWith('factory-modal-')) {
      for (const node of fragment.content.querySelectorAll('[id]')) node.id = node.id.replace(/^factory-preview-/, 'factory-modal-');
      for (const node of fresh.querySelectorAll('[aria-controls]')) node.setAttribute('aria-controls',node.getAttribute('aria-controls').replace(/^factory-preview-/, 'factory-modal-'));
    }
    if (fresh.id !== root.id) return null;
    for (const details of root.querySelectorAll('details[open]')) {
      const match = control(fresh, details.id);
      if (match) match.open = true;
    }
    for (const button of root.querySelectorAll('[data-factory-toggle][aria-expanded=true]')) {
      const match = control(fresh, button.id);
      if (match && !submitted?.closest('#' + CSS.escape(button.getAttribute('aria-controls')))) expand(fresh, match, true);
    }
    for (const form of root.querySelectorAll('form[data-dirty]')) {
      if (form !== submitted) restoreDraft(form, control(fresh, form.id));
    }
    const scroll = [];
    for (let el=root.parentElement; el; el=el.parentElement) {
      if (el.scrollTop || el.scrollLeft) scroll.push([el,el.scrollTop,el.scrollLeft]);
    }
    const focus = document.activeElement;
    const focusTarget = root.contains(focus) && focus.id ? control(fresh,focus.id) : null;
    root.replaceWith(fresh);
    if (fresh.closest('.ar-workspace[data-kind=open_orders]')) {
      document.dispatchEvent(new CustomEvent('apex:procurement-lifecycle-updated',{detail:{
        id:fresh.dataset.customerPo, status:fresh.dataset.customerStage, status_label:fresh.dataset.customerLabel, factory:true
      }}));
      fresh.dispatchEvent(new CustomEvent('apex:factory-projection-updated',{bubbles:true}));
    }
    // The existing View modal and the selected list row can describe the
    // same PO. Reconcile both from one response after a modal transaction.
    if (submitted && root.id.startsWith('factory-modal-')) {
      const preview = document.getElementById(root.id.replace('factory-modal-', 'factory-preview-'));
      if (preview && !pending.has(preview)) {
        if (preview.dataset.factoryRefresh === root.dataset.factoryRefresh) update(preview,html);
        else read(preview,new URL(preview.dataset.factoryRefresh,location.href).searchParams.get('delivery_page') || 1);
      }
    }
    const archive = fresh.closest('#factoryModalProgress')?.parentElement.querySelector('.hc-order-archive > summary') ||
      fresh.parentElement.querySelector('.hc-order-archive > summary');
    if (archive) archive.textContent = fresh.dataset.historyTitle;
    if (focusTarget && !focusTarget.closest('[hidden]')) focusTarget.focus({preventScroll:true});
    for (const [element,top,left] of scroll) {
      element.scrollTop = top;
      element.scrollLeft = left;
    }
    return fresh;
  }

  function start(root, kind) {
    const previous = pending.get(root);
    if (previous && (kind==='poll' || previous.kind==='save')) return null;
    previous?.controller.abort();
    const request = {kind, controller:new AbortController()};
    pending.set(root, request);
    return request;
  }

  const failure = root => tr(root, 'Could not save. Check the values and your permissions.', 'تعذّر الحفظ. تحقق من القيم والصلاحيات.');
  document.addEventListener('submit', async event => {
    const form = event.target;
    if (!form.matches('[data-factory-delivery],[data-factory-decision],[data-factory-language]')) return;
    event.preventDefault();
    const root = form.closest(selector);
    const button = event.submitter;
    const out = form.querySelector('[data-factory-error]') || root.querySelector('[data-factory-message]');
    if (form.hasAttribute('data-factory-decision')) {
      if (!button || button.name!=='decision') return;
      if (button.value==='REJECT' && !form.elements.reason.value.trim()) {
        out.textContent = tr(root,'Enter a reason to reject.','أدخل سبب الرفض.');
        form.elements.reason.focus();
        return;
      }
    }
    const job = start(root,'save');
    if (!job) return;
    const data = new FormData(form);
    if (button?.name) data.set(button.name,button.value);
    const params = new URL(root.dataset.factoryRefresh,location.href).searchParams;
    for (const key of ['mode','delivery_page','delivery_size']) data.set(key,params.get(key));
    if (form.hasAttribute('data-factory-delivery')) data.set('delivery_page','1');
    out.textContent = '';
    const buttons = root.querySelectorAll('button[type=submit]:enabled');
    buttons.forEach(b => { b.disabled = true; });
    try {
      const response = await fetch(form.action,{...options,method:'POST',body:data,headers,signal:job.controller.signal});
      if (response.status===409) {
        const changed = tr(root,'This order changed. Review the latest order before retrying.','تغير الطلب. راجع أحدث نسخة قبل إعادة المحاولة.');
        out.textContent = changed;
        const latest = await fetch(root.dataset.factoryRefresh,{...options,headers,signal:job.controller.signal});
        if (latest.ok) {
          const fresh = update(root,(await latest.json()).html);
          if (fresh) message(fresh,changed);
        }
        return;
      }
      if (!response.ok) throw new Error();
      const result = await response.json();
      const fresh = update(root,result.html,form);
      if (fresh && form.hasAttribute('data-factory-delivery')) message(fresh,tr(fresh,'Delivery request queued.','أُرسل طلب التسليم للمزامنة.'),true);
    } catch (_) {
      out.textContent = failure(root);
    } finally {
      buttons.forEach(b => { b.disabled = false; });
      pending.delete(root);
    }
  }, true);

  async function warehouses(form) {
    const root = form.closest(selector), search = form.querySelector('[data-delivery-search]');
    const url = new URL(root.dataset.factoryRefresh,location.href);
    url.searchParams.set('warehouses','1');url.searchParams.set('q',search.value.trim());
    const previous = warehouseSearches.get(form);
    if (previous?.url === url.href) return;
    previous?.controller.abort();
    const request = {url:url.href,controller:new AbortController()};
    warehouseSearches.set(form, request);
    const output = form.querySelector('[data-factory-error]');
    try {
      const result = await fetch(url,{...options,headers,signal:request.controller.signal});
      if (!result.ok) throw new Error();
      const data = await result.json();
      if (!form.isConnected || warehouseSearches.get(form)!==request) return;
      form.elements.warehouse_id.replaceChildren(new Option('—',''),...data.rows.map(w=>new Option(w.label,w.id)));
      output.textContent = data.rows.length ? '' : tr(root,'No matching warehouse.','لا يوجد مستودع مطابق.');
    } catch (err) {
      if (err.name!=='AbortError') output.textContent = tr(root,'Warehouse search unavailable.','بحث المستودعات غير متاح.');
    } finally {
      if (warehouseSearches.get(form)===request) warehouseSearches.delete(form);
    }
  }

  const editing = root => root.querySelector('form[data-dirty],input:focus,select:focus,textarea:focus');
  async function read(root, page, size) {
    const poll = page===undefined;
    if (poll && editing(root)) return;
    const job = start(root, poll?'poll':'history');
    if (!job) return;
    const url = new URL(root.dataset.factoryRefresh,location.href);
    const requestHeaders = {...headers};
    if (poll) requestHeaders['If-None-Match'] = '"' + root.dataset.factoryRevision + '"';
    else {
      url.searchParams.set('delivery_page',page);
      if (size) url.searchParams.set('delivery_size',size);
    }
    try {
      const response = await fetch(url,{...options,headers:requestHeaders,signal:job.controller.signal});
      if (response.status===304) return;
      if (!response.ok) throw new Error();
      const result = await response.json();
      if (pending.get(root)===job && !(poll && editing(root))) update(root,result.html);
    } catch (err) {
      if (!poll && err.name!=='AbortError') message(root,tr(root,'Could not load delivery requests.','تعذر تحميل طلبات التسليم.'));
    } finally {
      if (pending.get(root)===job) pending.delete(root);
    }
  }

  document.addEventListener('click',event => {
    const node = event.target.closest('[data-factory-toggle],[data-delivery-find],[data-delivery-page]');
    if (!node) return;
    const root = node.closest(selector);
    if (!root) return;
    if (node.hasAttribute('data-factory-toggle')) expand(root,node,node.getAttribute('aria-expanded')!=='true');
    else if (node.hasAttribute('data-delivery-find')) warehouses(node.form);
    else read(root,node.dataset.deliveryPage);
  });
  document.addEventListener('keydown',event => {
    if (event.key!=='Enter') return;
    if (event.target.matches('[data-delivery-search]')) {
      event.preventDefault();
      warehouses(event.target.form);
    } else if (event.target.matches('[data-delivery-size]')) {
      event.preventDefault();
      if (event.target.reportValidity()) read(event.target.closest(selector),1,event.target.value);
    } else if (event.target.closest('[data-factory-decision]') && event.target.matches('input')) {
      // Requester approval is always an explicit choice.
      event.preventDefault();
    }
  });
  document.addEventListener('input',event => {
    const form = event.target.closest('[data-factory-refresh] form');
    if (form) form.dataset.dirty = '1';
  });
  function refresh() {
    if (document.hidden) return;
    const visible = [...document.querySelectorAll(selector)].filter(root=>root.getClientRects().length);
    const root = visible.find(node=>node.closest('.erp-modal')) || visible[0];
    if (root) read(root);
  }
  setInterval(refresh,30000);
  window.addEventListener('apex:business-cache-invalidated',event=>{
    if (['changed','remote-change'].includes(event.detail?.reason)) refresh();
  });
})();
