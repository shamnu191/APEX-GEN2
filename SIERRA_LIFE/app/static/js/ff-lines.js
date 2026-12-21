(() => {
  'use strict';
  const el = name => document.getElementById('ff-' + name);
  const dialog = el('line-dialog');
  if (!dialog || dialog.dataset.ready) return;
  dialog.dataset.ready = 'true';
  const form = el('line-form'), search = el('staff-query'), size = el('staff-size');
  const tr = (en, ar) => document.getElementById('ff').lang === 'ar' ? ar : en;
  const selected = new Map();
  const hint = tr('Press Enter to search staff.', 'اضغط إدخال للبحث عن الموظفين.');
  el('staff-search').hidden = true;
  search.placeholder = hint;
  let rows = [], page = 1, pages = 1, query = '', perPage = 10;
  let busy = false, saving = false, controller;
  const retry = tr('Could not verify the account list. Retry or reload the page.', 'تعذّر التحقق من قائمة الحسابات. أعد المحاولة أو حدّث الصفحة.');
  const message = value => {
    el('line-message').textContent = value;
    el('line-message').hidden = !value;
  };
  function state(value) {
    busy = value;
    dialog.setAttribute('aria-busy',String(busy));
    el('line-save').disabled = busy || el('staff-loaded').value !== '1';
    el('staff-prev').disabled = busy || page <= 1;
    el('staff-next').disabled = busy || page >= pages;
    el('staff-page').textContent = page + ' / ' + Math.max(pages, 1);
    el('staff-every').hidden = pages <= 1;
    el('staff-all').disabled = busy || !rows.length;
    el('line-cancel').disabled = el('line-close').disabled = saving;
    ['staff-search','staff-clear','staff-every'].forEach(name => el(name).disabled = busy);
    el('staff-grid').inert = busy;
  }
  const label = row => row.name + (row.username === row.name ? '' : ' · ' + row.username) + ' · #' + row.login;
  function renderSelected() {
    const fragment = document.createDocumentFragment();
    for (const [id, person] of selected) {
      const row = document.createElement('div');
      row.id = 'ff-staff-chip-' + id;
      const text = document.createElement('bdi');
      text.textContent = label(person);
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'ff-secondary';
      remove.id = 'ff-staff-remove-' + id;
      remove.textContent = '×';
      remove.setAttribute('aria-label',tr('Remove ','إزالة ') + label(person));
      remove.addEventListener('click', () => {
        selected.delete(id);
        renderSelected();
      });
      row.append(text,remove);
      fragment.append(row);
    }
    el('staff-selected').replaceChildren(fragment);
    el('staff-count').textContent = String(selected.size);
    let matches = 0;
    for (const person of rows) {
      const input = el('staff-user-' + person.id);
      input.checked = selected.has(person.id);
      if (input.checked) matches++;
    }
    el('staff-all').checked = matches > 0 && matches === rows.length;
    el('staff-all').indeterminate = matches > 0 && matches < rows.length;
  }
  function renderRows() {
    const fragment = document.createDocumentFragment();
    for (const person of rows) {
      const field = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.id = 'ff-staff-user-' + person.id;
      input.value = person.id;
      input.addEventListener('change', () => {
        if (input.checked) selected.set(person.id,person);
        else selected.delete(person.id);
        renderSelected();
      });
      const text = document.createElement('bdi');
      text.textContent = label(person);
      field.append(input,text);
      fragment.append(field);
    }
    if (!rows.length) fragment.append(tr('No matching active staff.','لا يوجد موظفون نشطون مطابقون.'));
    el('staff-list').replaceChildren(fragment);
    renderSelected();
  }
  async function requestPage(n, limit, signal, initial=false, membersOnly=false) {
    const url = new URL(dialog.dataset.lookup,location.origin);
    if (membersOnly) url.searchParams.set('members_only','1');
    else {
      url.searchParams.set('page',n);
      url.searchParams.set('size',limit);
      url.searchParams.set('q',query);
    }
    if (initial && el('line-id').value) {
      url.searchParams.set('line_id',el('line-id').value);
      url.searchParams.set('snapshot',el('line-snapshot').value);
    }
    const response = await fetch(url,{erpSkipLoading:true,headers:{Accept:'application/json'},cache:'no-store',signal});
    const body = await response.json().catch(() => ({}));
    if (!response.ok || !Array.isArray(body.rows)) throw new Error(body.error || retry);
    return body;
  }
  async function load(n, every=false, membersOnly=false) {
    if (busy) return;
    const signal = (controller = new AbortController()).signal;
    const initial = el('staff-loaded').value !== '1';
    state(true);
    message('');
    try {
      if (every) {
        // Only a deliberate selection across pages enumerates the full match.
        const matching = new Map();
        let i = 1, last;
        do {
          const body = await requestPage(i,100,signal);
          last = body.pages;
          body.rows.forEach(user => matching.set(user.id,user));
        } while (++i <= last);
        if (signal.aborted) return;
        matching.forEach((u,id)=>selected.set(id,u));
        renderSelected();
        return;
      }
      const result = await requestPage(n,perPage,signal,initial,membersOnly);
      if (signal.aborted) return;
      page = result.page;
      pages = result.pages;
      rows = result.rows;
      if (initial) {
        if (el('line-id').value && !Array.isArray(result.selected)) throw new Error(retry);
        (result.selected || []).forEach(u => selected.set(u.id,u));
        el('staff-unavailable').hidden = !result.unavailable;
        el('staff-loaded').value = '1';
      }
      renderRows();
      if (membersOnly) el('staff-list').textContent = hint;
    } catch (error) {
      if (!signal.aborted) message(error.message || retry);
    } finally {
      if (!signal.aborted) state(false);
    }
  }
  function open(line={}) {
    form.reset();
    const edit = !!line.lineId;
    el('line-saved').hidden = true;
    el('line-id').value = line.lineId || '';
    el('line-snapshot').value = line.snapshot || '';
    el('line-code').readOnly = edit;
    el('line-code').value = line.code || '';
    el('line-name').value = line.name || '';
    el('line-active').checked = !edit || line.active === '1';
    el('line-heading').textContent = el('line-heading').dataset[edit ? 'edit' : 'new'];
    el('staff-loaded').value = '0';
    el('staff-unavailable').hidden = true;
    query = '';
    page = pages = 1;
    perPage = 10;
    selected.clear();
    rows = [];
    el('staff-list').replaceChildren();
    renderSelected();
    dialog.showModal();
    el(edit ? 'line-name' : 'line-code').focus();
    message('');
    if (edit) load(1,false,true);
    else {
      el('staff-loaded').value = '1';
      el('staff-list').textContent = hint;
      state(false);
    }
  }
  function close() {
    if (saving) return;
    controller?.abort();
    busy = false;
    dialog.close();
  }
  el('line-add').addEventListener('click', () => open());
  el('lines').addEventListener('click', e => {
    const edit = e.target.closest('button[data-line-id]');
    if (edit) open(edit.dataset);
  });
  dialog.addEventListener('cancel', e => {e.preventDefault();close();});
  el('line-close').addEventListener('click',close);
  el('line-cancel').addEventListener('click',close);
  window.ApexEnter.bind(search, () => {
    if (saving) return;
    controller?.abort();
    busy = false;
    query = search.value.trim();
    load(1);
  });
  el('staff-clear').addEventListener('click', () => {query = search.value = ''; load(1);});
  size.addEventListener('keydown', e => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    if (busy || !size.reportValidity()) return;
    perPage = size.valueAsNumber || 10;
    size.value = perPage;
    load(1);
  });
  el('staff-prev').addEventListener('click',()=>load(page-1));
  el('staff-next').addEventListener('click',()=>load(page+1));
  el('staff-every').addEventListener('click',()=>load(1,true));
  el('staff-all').addEventListener('change', e => {
    for (const u of rows) {
      if (e.target.checked) selected.set(u.id,u);
      else selected.delete(u.id);
    }
    renderSelected();
  });
  form.addEventListener('submit',async e => {
    e.preventDefault();
    if (busy || saving || el('staff-loaded').value !== '1') return;
    const data = new FormData(form);
    selected.forEach((u,id) => data.append('staff',id));
    saving = true;
    state(true);
    message('');
    try {
      const response = await fetch(form.action,{method:'POST',erpSkipLoading:true,headers:{Accept:'application/json'},body:data});
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.ok) throw new Error(result.error || tr('Check access and refresh the line before retrying.', 'تحقق من الصلاحيات وحدّث الخط قبل إعادة المحاولة.'));
    } catch(error) {
      message(error.message);
      return;
    } finally {
      saving = false;
      state(false);
    }
    close();
    el('line-saved').hidden = false;
    try {
      const res = await fetch(location.href,{erpSkipLoading:true,cache:'no-store',headers:{'X-Apex-Material':'window'}});
      const doc = new DOMParser().parseFromString(await res.text(),'text/html');
      const updated = doc.getElementById('ff-line-register');
      const view=doc.getElementById('ff-register-window');
      if (!res.ok || !updated || !view || view.dataset.workspace!=='life' ||
          view.dataset.owner!==document.getElementById('ff').dataset.owner) throw new Error();
      el('line-register').replaceWith(updated);
    } catch {
      el('line-saved').textContent=tr('Saved. Refresh to see the latest lines.', 'تم الحفظ. حدّث لعرض أحدث الخطوط.');
    }
  });
})();
