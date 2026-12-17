(() => {
  'use strict';
  const root = document.getElementById('ff');
  if (!root || root.dataset.dispatchBound) return;
  root.dataset.dispatchBound = '1';
  const byId = id => document.getElementById(id);
  const tr = (en, ar) => root.dir === 'rtl' ? ar : en;
  let picks = byId('ship-picks');
  let inputs = [...(picks?.querySelectorAll('[data-free]') || [])];
  // Stage and text filters are draft values until Enter or Search is used.

  function sum() {
    picks = byId('ship-picks');
    inputs = [...(picks?.querySelectorAll('[data-free]') || [])];
    if (!picks || picks.matches('[data-compact-dispatch]') || !byId('ship-total') || !byId('ship-prepare')) return;
    const units = new Map();
    for (const el of inputs) {
      const n = /^\d+$/.test(el.value) ? BigInt(el.value) : 0n;
      el.setCustomValidity(n > BigInt(el.dataset.free)
        ? tr('Exceeds available quantity', 'تتجاوز الكمية المتاحة') : '');
      const remaining=el.closest('td')?.querySelector('[data-pick-remaining]');
      if(remaining)remaining.textContent=(BigInt(el.dataset.free)-n).toLocaleString()+' '+tr('remaining','متبقي');
      if (!n) continue;
      const row = units.get(el.dataset.unit) || {name: el.dataset.label, qty: 0n};
      row.qty += n;
      units.set(el.dataset.unit, row);
    }
    byId('ship-total').textContent = !units.size ? '' :
      tr('Selected · ', 'المحدد · ') + [...units.values()].map(u => u.qty.toLocaleString() + ' ' + u.name).join(' · ');
    byId('ship-prepare').disabled = !units.size || !!picks.dataset.saving;
  }
  root.addEventListener('click', event => {
    if (!event.target.closest('#ship-all') || event.target.closest('[data-compact-dispatch]')) return;
    sum();
    inputs.forEach(el => { el.value = el.dataset.free; });
    sum();
  });
  root.addEventListener('input', event => { if (event.target.closest('#ship-picks')) sum(); });
  document.addEventListener('ff:updated', sum);
  sum();

  async function confirmAction(form) {
    if(form===picks && window.ApexShippingSources)return window.ApexShippingSources.confirm(form,inputs);
    const title = form.querySelector('button[type=submit],button:not([type])').textContent.trim();
    const ref = form.dataset.ref || byId('shipping-detail').dataset.ref;
    const details = form === picks
      ? inputs.filter(el => /^\d+$/.test(el.value) && BigInt(el.value) > 0n)
        .map(el => el.dataset.name + ' × ' + el.value + ' ' + el.dataset.label)
      : [...root.querySelectorAll('#ship-lines [data-batches]')].map(el => el.dataset.batches);
    if (form.id === 'ship-dispatch') {
      details.push(tr('Verify batches and documents. Dispatch deducts this stock immediately.',
        'تحقق من الدفعات والمستندات. يخصم المخزون فور الإرسال.'));
    }
    return (await window.erpConfirm({title:"Confirm Dispatch",message:title + ' · ' + ref + '?\n' + details.join('\n'),confirmText:"Confirm Dispatch"}));
  }

  async function renderSaved(url, picking, message) {
    const target = new URL(url, location.href);
    if (target.origin !== location.origin) throw Error();
    if (!picking) target.search = location.search;
    const response = await fetch(target, {cache: 'no-store', credentials: 'same-origin'});
    if (!response.ok || response.redirected) throw Error();
    const page = new DOMParser().parseFromString(await response.text(), 'text/html');
    const detail = page.getElementById('shipping-detail');
    if (!detail || page.getElementById('ff')?.dataset.owner !== root.dataset.owner) throw Error();
    const content = byId('ff-content');
    const opened = [...content.querySelectorAll('details[open][id]')].map(el => el.id);
    const top = window.scrollY;
    const notice = document.createElement('span');
    notice.className = 'ff-ok';
    notice.id = 'ship-result';
    notice.role = 'status';
    notice.textContent = message;
    detail.querySelector('#ship-meta .ff-toolbar').append(notice);
    if (picking) {
      // Enter the actual reserved shipment after the transaction. Never re-submit the pick form.
      byId('ship-filter')?.remove();
      byId('ff-filters-toggle').hidden = true;
      root.dataset.screen = page.getElementById('ff').dataset.screen;
      history.replaceState(history.state, '', target);
      document.title = page.title;
    }
    content.replaceChildren(detail);
    opened.forEach(id => { if (byId(id)?.matches('details')) byId(id).open = true; });
    document.dispatchEvent(new CustomEvent('ff:updated'));
    if (!picking) window.scrollTo({top, behavior: 'instant'});
    else detail.scrollIntoView({block: 'nearest'});
  }

  root.addEventListener('submit', async event => {
    const form = event.target;
    picks = byId('ship-picks');
    inputs = [...(picks?.querySelectorAll('[data-free]') || [])];
    if (event.defaultPrevented || !form.matches('[data-confirm-ship]')) return;
    event.preventDefault();
    const content = byId('ff-content');
    if (content.dataset.saving) return;
    try { if(!await confirmAction(form))return; } catch(error) {
      const notice=document.createElement('p');notice.className='ff-error';notice.setAttribute('role','alert');notice.textContent=error.message;form.append(notice);return;
    }
    const data = new FormData(form);
    content.dataset.saving = form.dataset.saving = '1';
    form.querySelector('[role=alert]')?.remove();
    const buttons = [...content.querySelectorAll('[data-confirm-ship] button:enabled')];
    buttons.forEach(button => { button.disabled = true; });
    let saved;
    try {
      const response = await fetch(form.getAttribute('action') || location.href, {
        method: 'POST', body: data, headers: {Accept: 'application/json'}, credentials: 'same-origin'
      });
      const result = await response.json().catch(() => null);
      if (!response.ok || !result?.ok) {
        throw Error(result?.error || tr('Unable to confirm. Check the current shipment before retrying.',
          'تعذر التأكيد. تحقق من الشحنة الحالية قبل إعادة المحاولة.'));
      }
      saved = result.url;
      await renderSaved(saved, form === picks, result.message);
    } catch (error) {
      const notice = document.createElement('div');
      notice.setAttribute('role', 'alert');
      notice.className = 'ff-error';
      if (saved) {
        const link = document.createElement('a');
        link.href = saved;
        link.textContent = tr('Saved. Open the updated shipment.', 'تم الحفظ. افتح الشحنة المحدثة.');
        notice.append(link);
      } else {
        notice.textContent = error.message;
      }
      form.append(notice);
    } finally {
      if (!saved) {
        delete form.dataset.saving;
        buttons.forEach(button => { button.disabled = false; });
      }
      if (!saved || !form.isConnected) delete content.dataset.saving;
    }
  });
})();
