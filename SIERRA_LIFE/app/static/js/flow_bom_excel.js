/* No traffic until a Finished Products action opens this dialog. */
(() => {
  'use strict';
  const el = part => document.getElementById('ff-bom-' + part);
  const modal = el('excel');
  if (!modal || modal.dataset.bound) return;
  modal.dataset.bound = '1';
  const tr = (en, ar) => document.getElementById('ff').dir === 'rtl' ? ar : en;
  const titles = {
    new: tr('New', 'جديد'), changed: tr('Changed', 'تعديل'), unchanged: tr('Unchanged', 'دون تغيير'),
    invalid: tr('Invalid', 'غير صالح')
  };
  const grid = el('grid'), wrap = el('scroll');
  const templateTitle = el('title').textContent;
  let data, page = 0, reviewing = false, loading = false, dirty = false, scroll = [0, 0], filter = '';
  const node = (tag, value, cls) => {
    const item = document.createElement(tag);
    if (value !== undefined) item.textContent = value;
    if (cls) item.className = cls;
    return item;
  };
  const notify = (value = '', error = false) => {
    el('notice').hidden = !value;
    el('notice').textContent = value;
    el('notice').classList.toggle('bx-error', error);
  };
  function payload() {
    const {token, rows, groups, selected} = data;
    return {token, rows, groups, selected};
  }
  function existingFilters(url) {
    const source = new URL(document.getElementById('ff-export-finished')?.href || location.href);
    for (const key of ['q', 'status', 'line_id', 'bom', 'sort']) {
      if (source.searchParams.has(key)) url.searchParams.set(key, source.searchParams.get(key));
    }
  }
  async function api(action, body) {
    const url = new URL(modal.dataset[action], location.href);
    const headers = {Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest'};
    const opts = {headers, credentials: 'same-origin', cache: 'no-store', erpSkipLoading: true};
    if (body) {
      headers['X-CSRFToken'] = modal.dataset.csrf;
      opts.method = 'POST';
      if (body instanceof FormData) opts.body = body;
      else {
        opts.body = JSON.stringify(body);
        headers['Content-Type'] = 'application/json';
      }
    } else existingFilters(url);
    const res = await fetch(url, opts);
    if (res.ok && action === 'download' && (res.headers.get('content-type') || '').includes('spreadsheetml')) {
      return res.blob();
    }
    const result = await res.json().catch(() => null);
    if (res.redirected || !res.ok || !result?.ok) {
      throw new Error(result?.error || result?.message || tr('Check your session and Finished Products access, then retry.', 'تحقق من الجلسة وصلاحيات المنتجات النهائية ثم أعد المحاولة.'));
    }
    return result;
  }
  async function run(task) {
    if (loading) return;
    loading = true;
    modal.setAttribute('aria-busy', 'true');
    for (const part of ['work', 'actions', 'open', 'close']) el(part).inert = true;
    notify(tr('Working…', 'جارٍ التنفيذ…'));
    try {await task();}
    catch (err) {notify(err.message, true);}
    finally {
      for (const part of ['work', 'actions', 'open', 'close']) el(part).inert = false;
      modal.removeAttribute('aria-busy');
      loading = false;
      if (el('notice').textContent === tr('Working…', 'جارٍ التنفيذ…')) notify();
    }
  }
  function options(name, values) {
    const frag = document.createDocumentFragment();
    for (const label of values) frag.append(new Option(label, label));
    el(name).replaceChildren(frag);
  }
  const pageSize = () => reviewing ? 25 : Math.min(25, Math.max(1, Math.floor(3100 / (4 + data.groups * 3))));
  const visibleReports = () => filter ? data.reports.filter(r => r.status === filter) : data.reports;
  function pages() {
    const size = pageSize(), len = reviewing ? visibleReports().length : data.rows.length;
    page = Math.max(0, Math.min(page, Math.ceil(len / size) - 1));
    const begin = page * size, end = Math.min(begin + size, len);
    el('range').textContent = (len ? (begin + 1) : 0) + '–' + end + ' / ' + len;
    el('prev').disabled = begin === 0;
    el('next').disabled = end === len;
    el('pages').hidden = len <= size;
    return [begin, end];
  }
  function count() {
    el('count').textContent = data.rows.length + (data.rows.length === 1 ? tr(' product · ', ' منتج · ') : tr(' products · ', ' منتج · ')) +
      data.groups + tr(' material groups', ' مجموعات مواد');
  }
  const rawLabel = n => tr('Raw Material ', 'المادة الخام ') + n;
  const type = c => c < 2 ? ['code', 'name'][c] : ['unit', 'material', 'weight'][c % 3];
  const title = c => c < 4 ? [tr('Item Code', 'رمز الصنف'), tr('Product Name', 'اسم المنتج'),
    tr('Product Weight', 'وزن المنتج'), tr('UOM', 'الوحدة')][c] :
    [tr('UOM', 'الوحدة'), rawLabel(Math.floor((c-4)/3)+1), tr('Weight', 'الوزن')][c % 3];
  function appendCells(row, index, start, end, last) {
    const frag = document.createDocumentFragment();
    for (let c = start; c < end; c++) {
      const kind = type(c);
      const cell = node(index < 0 ? 'th' : 'td', undefined, 'bx-' + kind);
      const label = title(c);
      if (index < 0) {
        cell.textContent = label;
        cell.scope = 'col';
      } else if (c < 2) {
        cell.textContent = cell.title = data.rows[index][c];
      } else {
        const input = node('input');
        input.type = 'text';
        input.size = 1;
        input.id = 'ff-bom-cell-' + (index + 2) + '-' + (c + 1);
        input.dataset.col = c;
        input.autocomplete = 'off';
        input.spellcheck = false;
        input.title = input.value = data.rows[index][c] || '';
        input.setAttribute('aria-label', data.rows[index][0] + ' · ' +
          (c >= 5 && kind !== 'material' ? rawLabel(Math.floor((c-4)/3)+1) + ' · ' : '') + label);
        if (kind === 'weight') input.inputMode = 'decimal';
        else input.setAttribute('list', kind === 'material' ? 'ff-bom-materials' : 'ff-bom-units');
        cell.append(input);
      }
      frag.append(cell);
    }
    row.insertBefore(frag, last || null);
  }
  function header() {
    const row = node('tr');
    appendCells(row, -1, 0, 4 + data.groups * 3);
    const end = node('th', undefined, 'bx-last');
    const button = node('button', tr('+ Add Raw Material', '+ إضافة مادة خام'), 'ff-secondary');
    button.id = 'ff-bom-add';
    button.type = 'button';
    button.disabled = data.groups >= data.limit;
    button.addEventListener('click', addGroup);
    end.append(button);
    row.append(end);
    grid.tHead.replaceChildren(row);
  }
  function body() {
    const [from, end] = pages(), frag = document.createDocumentFragment();
    for (let i = from; i < end; i++) {
      const row = node('tr');
      row.dataset.index = i;
      appendCells(row, i, 0, 4 + data.groups * 3);
      row.append(node('td', tr('Row ', 'الصف ') + (i+2), 'bx-last'));
      frag.append(row);
    }
    grid.tBodies[0].replaceChildren(frag);
  }
  function addGroup() {
    if (data.groups >= data.limit) return;
    const size = pageSize(), start = 4 + data.groups * 3;
    data.groups++;
    const head = grid.tHead.rows[0];
    appendCells(head, -1, start, start+3, head.lastElementChild);
    if (size !== pageSize()) {
      page = Math.floor(page * size / pageSize());
      body();
    } else {
      for (const row of grid.tBodies[0].rows) appendCells(row, Number(row.dataset.index), start, start+3, row.lastElementChild);
    }
    el('add').disabled = data.groups >= data.limit;
    data.review = null;
    dirty = true;
    count();
    wrap.scrollLeft = wrap.scrollWidth;
  }
  grid.addEventListener('input', event => {
    const field = event.target;
    if (!field.matches('input[data-col]')) return;
    const row = data.rows[Number(field.closest('tr').dataset.index)];
    const c = Number(field.dataset.col);
    while (row.length <= c) row.push('');
    field.title = row[c] = field.value;
    dirty = true;
    data.review = null;
  });
  function recipe(cells) {
    const part = node('div', undefined, 'bx-recipe');
    if (!cells?.some(Boolean)) return node('span', '—');
    part.append(node('strong', [cells[0], cells[1]].filter(Boolean).join(' ')));
    for (let i = 2; i < cells.length; i += 3) {
      const triple = cells.slice(i, i+3);
      if (!triple.some(Boolean)) continue;
      const row = node('div');
      row.append(node('span', triple[0] || '—'), node('b', triple.slice(1).join(' ')));
      part.append(row);
    }
    return part;
  }
  function lineSelect(report) {
    const select = node('select');
    select.id = 'ff-bom-line-' + report.row;
    select.setAttribute('aria-label', tr('Production line for row ', 'خط الإنتاج للصف ') + report.row);
    select.add(new Option(tr('Select production line', 'اختر خط الإنتاج'), ''));
    for (const [id, name] of Object.entries(data.lines).sort((a,b) => a[1].localeCompare(b[1]))) {
      select.add(new Option(name, id));
    }
    select.value = data.selected[report.row] || '';
    select.addEventListener('change', () => {
      data.selected[report.row] = select.value;
      data.review = null;
      dirty = true;
      actions();
      select.closest('.bx-entry').querySelector('.bx-error').textContent =
        tr('Review changes again to validate this line.', 'راجع التعديلات مجددًا للتحقق من الخط.');
    });
    return select;
  }
  function results() {
    const [from, end] = pages(), frag = document.createDocumentFragment();
    for (const report of visibleReports().slice(from, end)) {
      const index = report.row - 2, row = data.rows[index];
      const card = node('article', undefined, 'bx-entry');
      const product = node('div', undefined, 'bx-product');
      product.append(node('span', titles[report.status], 'bx-status bx-' + report.status),
        node('small', tr('Row ', 'الصف ') + report.row), node('strong', row[0] + ' · ' + row[1]));
      if (report.choose) product.append(lineSelect(report));
      else if (report.line) product.append(node('span', report.line));
      const details = node('div', undefined, 'bx-comparison');
      if (report.previous.length && report.status !== 'unchanged') {
        const old = node('div');
        old.append(node('small', tr('Current recipe', 'الوصفة الحالية')), recipe(report.previous));
        details.append(old);
      }
      const next = node('div');
      next.append(node('small', report.status === 'unchanged' ? tr('Saved', 'محفوظ') :
        tr('Proposed per piece', 'المقترح لكل قطعة')),
        recipe(report.status === 'unchanged' && report.previous.length ? report.previous : row.slice(2)));
      details.append(next);
      const alerts = node('div', undefined, 'bx-error');
      for (const msg of report.errors) alerts.append(node('div', msg));
      for (const removal of report.removed) {
        alerts.append(node('div', tr('Remove ingredient · ', 'حذف مادة · ') + removal[0] + ' · ' + removal.slice(1).join(' ')));
      }
      const edit = node('button', tr('Edit row', 'تعديل الصف'), 'ff-secondary');
      edit.type = 'button';
      edit.id = 'ff-bom-edit-' + report.row;
      edit.addEventListener('click', () => {
        reviewing = false;
        page = Math.floor(index / pageSize());
        scroll = [0,0];
        show();
        const target = grid.querySelector('tr[data-index="' + index + '"]');
        target.querySelector('input')?.focus({preventScroll:true});
        target.scrollIntoView({block:'center'});
      });
      card.append(product, details, edit, alerts);
      frag.append(card);
    }
    el('results').replaceChildren(frag);
    el('results').scrollTop = 0;
    el('totals').replaceChildren();
    for (const key of Object.keys(titles)) {
      const button = node('button', titles[key] + ' ' + data.counts[key], 'bx-status bx-' + key);
      button.type = 'button';
      button.id = 'ff-bom-filter-' + key;
      button.setAttribute('aria-pressed', String(filter === key));
      button.disabled = !data.counts[key];
      button.addEventListener('click', () => {filter = filter === key ? '' : key; page = 0; results();});
      el('totals').append(button);
    }
  }

  function actions() {
    const valid = reviewing && !!data.review;
    el('approval').hidden = el('confirm').hidden = !valid;
    el('review').hidden = valid || !data.rows.length;
    el('download').hidden = !data.rows.length;
    el('back').hidden = !reviewing;
    el('replace-label').hidden = !data.counts?.changed;
    el('confirm').disabled = !valid || !el('reason').value.trim() || (!!data.counts?.changed && !el('replace').checked);
  }
  function show() {
    notify();
    el('work').hidden = el('actions').hidden = false;
    el('title').textContent = reviewing ? tr('Review BOM changes', 'مراجعة تغييرات المواد') : templateTitle;
    el('guide').hidden = wrap.hidden = reviewing;
    el('totals').hidden = el('results').hidden = !reviewing;
    el('replace').checked = false;
    count();
    actions();
    if (!data.rows.length) notify(tr('No matching products. Change the register filters and reopen the template.', 'لا توجد منتجات مطابقة. غيّر عوامل التصفية وأعد فتح القالب.'));
    if (reviewing) {
      const order = {invalid: 0, changed: 1, new: 2, unchanged: 3};
      data.reports.sort((a, b) => order[a.status] - order[b.status] || a.row - b.row);
      results();
      if (data.counts.invalid) notify(tr('Resolve invalid rows and review again. Nothing has been saved.', 'صحح الصفوف غير الصالحة وراجعها مجددًا. لم يتم حفظ أي تغييرات.'), true);
      else if (!data.review) notify(tr('All recipes are unchanged. No new versions are needed.', 'جميع الوصفات دون تغيير. لا حاجة إلى إصدارات جديدة.'));
    } else {
      header();
      body();
      wrap.scrollTo(...scroll);
    }
  }
  function allowDiscard() {
    return !dirty || window.confirm(tr('Discard unsaved changes to this template?', 'تجاهل تغييرات القالب غير المحفوظة؟'));
  }
  function open(file) {
    if (loading || !allowDiscard()) return;
    if (!modal.open) modal.showModal();
    run(async () => {
      let result;
      if (file) {
        const form = new FormData();
        form.append('file', file);
        result = await api('upload', form);
      } else result = await api('template');
      data = result;
      data.selected = {};
      el('reason').value = '';
      filter = '';
      dirty = false;
      page = 0;
      reviewing = Boolean(file);
      scroll = [0,0];
      options('materials', data.materials);
      options('units', data.units);
      show();
    });
  }
  el('template').addEventListener('click', () => open());
  for (const trigger of ['open', 'upload']) el(trigger).addEventListener('click', () => el('file').click());
  el('file').addEventListener('change', event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (file) open(file);
  });
  for (const [id, step] of [['prev', -1], ['next', 1]]) el(id).addEventListener('click', () => {
    page += step;
    if (reviewing) results();
    else {body(); wrap.scrollTop = 0;}
  });
  el('review').addEventListener('click', () => run(async () => {
    if (!reviewing) scroll = [wrap.scrollLeft, wrap.scrollTop];
    const result = await api('review', payload());
    data.review = null;
    Object.assign(data, result);
    reviewing = true;
    filter = '';
    page = 0;
    show();
  }));
  el('back').addEventListener('click', () => {
    reviewing = false;
    page = 0;
    data.review = null;
    show();
  });
  el('download').addEventListener('click', () => run(async () => {
    const blob = await api('download', payload());
    const link = node('a');
    link.href = URL.createObjectURL(blob);
    link.download = 'Sierra_Life_BOM_Template.xlsx';
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    dirty = Object.keys(data.selected).length > 0;
  }));
  el('replace').addEventListener('change', actions);
  el('reason').addEventListener('input', actions);
  el('confirm').addEventListener('click', () => run(async () => {
    if (el('confirm').disabled || !data.review) return;
    const result = await api('confirm', {...payload(), reason: el('reason').value.trim(),
      replace: el('replace').checked, review: data.review});
    dirty = false;
    modal.close();
    document.dispatchEvent(new CustomEvent('ff:master-imported'));
    const feedback = node('div', result.saved === 1 ? tr('BOM saved and activated.', 'تم حفظ قائمة المواد وتفعيلها.') :
      result.saved + tr(' BOMs saved and activated.', ' من قوائم المواد تم حفظها وتفعيلها.'), 'ff-feedback ff-ok');
    feedback.id = 'ff-bom-feedback';
    feedback.setAttribute('role', 'status');
    el('feedback')?.remove();
    document.getElementById('ff-master-finished').querySelector('.ff-register-head').after(feedback);
  }));
  el('close').addEventListener('click', () => {if (!loading && allowDiscard()) modal.close();});
  modal.addEventListener('cancel', e => {if (loading || !allowDiscard()) e.preventDefault();});
  window.addEventListener('apex:workspace-access-revoked', () => {
    if (modal.open) modal.close();
    el('template').hidden = el('upload').hidden = true;
  });
  modal.addEventListener('close', () => {
    data = null;
    dirty = false;
    grid.tHead.replaceChildren();
    grid.tBodies[0].replaceChildren();
    for (const target of ['materials','units','results','totals']) el(target).replaceChildren();
    el('work').hidden = el('actions').hidden = true;
    el('title').textContent = templateTitle;
    el('count').textContent = '';
    el('reason').value = '';
  });
})();

