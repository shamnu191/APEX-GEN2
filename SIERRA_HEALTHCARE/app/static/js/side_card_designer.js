(() => {
  'use strict';
  const root = document.getElementById('sideCardDesigner');
  if (!root) return;
  const catalog = JSON.parse(document.getElementById('sideCardCatalog').textContent);
  const renderer = window.ApexSideCards;
  const module = document.getElementById('scModule'), sub = document.getElementById('scSubmodule');
  const size = document.getElementById('scSize'), fields = document.getElementById('scFields');
  const widths = document.getElementById('scWidths'), widthStatus = document.getElementById('scWidthStatus');
  const preview = document.getElementById('scPreview'), status = document.getElementById('scStatus');
  const save = document.getElementById('scSave'), reset = document.getElementById('scReset');
  const open = document.getElementById('scOpen'), retry = document.getElementById('scRetry');
  const settings = document.getElementById('scSettings');
  let config, draft, records = [], revision = 0, controller, loaded = false;
  let previewError = false, busy = false, selectedIndex = 0;
  const option = (value, label) => {
    const element = document.createElement('option'); element.value = value; element.textContent = label; return element;
  };
  const copy = value => ({ ...value, fields: [...value.fields], column_widths: [...value.column_widths] });
  const labelFor = key => config.fields_available.find(field => field.id === key)?.label || key;
  function validate() {
    const selected = draft?.fields.length || 0;
    const valid = selected > 0 && renderer.validWidths(draft.column_widths, selected);
    const total = draft?.column_widths.reduce((sum, width) => sum + (Number.isFinite(width) ? width : 0), 0) || 0;
    widthStatus.textContent = !selected ? 'Select at least one information field.' : valid
      ? `Total: ${total}%. The status badge has its own reserved space.`
      : `Total: ${total}%. Enter whole percentages of at least 15% that total 100%. Preview proportions are provisional until valid.`;
    widthStatus.classList.toggle('sc-error', !valid);
    save.disabled = busy || !valid; reset.disabled = busy || !config;
    return valid;
  }
  function changed() {
    open.hidden = true; status.textContent = 'Unsaved changes'; validate(); redraw();
  }
  function redraw() {
    preview.dataset.module = config.module; preview.replaceChildren();
    const native = ['operations.order_tracking', 'invoices.list_invoices'].includes(config.key);
    const split = document.createElement('div'); split.className = native ? 'aw-split' : 'ar-split';
    const queue = document.createElement('section'); queue.className = native ? 'aw-panel aw-index' : 'ar-queue';
    const heading = document.createElement('div'); heading.className = native ? 'aw-panel-head' : 'ar-queue-head'; heading.textContent = config.label;
    const list = document.createElement('div'); list.className = native ? 'aw-card-list' : 'ar-list'; queue.append(heading, list);
    const detail = document.createElement('section'); detail.className = native ? 'aw-panel ar-detail' : 'ar-detail';
    const title = document.createElement('h2'); title.textContent = 'Selected record';
    const facts = document.createElement('div'); facts.className = 'ar-metadata'; detail.append(title, facts);
    split.append(queue, detail); preview.append(split);
    renderer.apply(split, list, draft, records.some(record => record.statusText));
    function select(index) {
      selectedIndex = index;
      list.querySelectorAll('.sc-record').forEach((element, i) => {
        element.setAttribute('aria-pressed', String(i === index)); element.classList.toggle('is-selected', i === index);
      });
      facts.replaceChildren();
      for (const field of (config.preview_fields || config.fields_available)) {
        const entry = document.createElement('div'); entry.className = 'ar-fact';
        const label = document.createElement('small'); label.textContent = field.label;
        const value = document.createElement('strong'); value.textContent = String(records[index].val(field.id) || '—');
        value.title = String(records[index].title?.(field.id) || value.textContent);
        entry.append(label, value); facts.append(entry);
      }
    }
    records.forEach((record, index) => {
      const button = renderer.render(record, draft); button.classList.add(native ? 'aw-record' : 'ar-record');
      button.onclick = () => select(index); list.append(button);
    });
    if (records.length) select(Math.min(selectedIndex, records.length - 1));
    else {
      const message = document.createElement('p'); message.className = 'ar-empty';
      message.textContent = previewError ? 'Preview could not be loaded. Use Retry Preview below.' : loaded
        ? 'No matching authorized records. Your layout can still be saved.' : 'Loading your records…'; list.append(message);
    }
  }
  function widthControls() {
    widths.replaceChildren();
    draft.fields.forEach((key, index) => {
      const label = document.createElement('label'); label.className = 'sc-width-choice';
      const caption = document.createElement('span'); caption.textContent = `Column ${index + 1} width · ${labelFor(key)}`;
      const control = document.createElement('span'); control.className = 'sc-width-input';
      const input = document.createElement('input'); input.type = 'number'; input.min = '15'; input.max = '100'; input.step = '1';
      input.value = Number.isFinite(draft.column_widths[index]) ? String(draft.column_widths[index]) : '';
      input.dataset.columnIndex = String(index); input.setAttribute('aria-label', `Column ${index + 1} Width`);
      input.setAttribute('aria-describedby', 'scWidthStatus'); input.disabled = busy || draft.fields.length === 1;
      input.addEventListener('input', () => {
        if (busy) return; draft.column_widths[index] = input.value === '' ? null : Number(input.value);
        input.setAttribute('aria-invalid', String(!Number.isInteger(draft.column_widths[index]) || draft.column_widths[index] < 15 || draft.column_widths[index] > 100));
        changed();
      });
      const suffix = document.createElement('span'); suffix.textContent = '%'; suffix.setAttribute('aria-hidden', 'true');
      control.append(input, suffix); label.append(caption, control); widths.append(label);
    });
    validate();
  }
  function updateFieldWidths(previousFields, previousWidths) {
    // Preserve proportional sizes of retained fields when adding/removing a
    // slot. Ordering controls leave widths attached to column positions.
    const count = draft.fields.length;
    if (!count) { draft.column_widths = []; return; }
    if (count === 1) { draft.column_widths = [100]; return; }
    const added = draft.fields.filter(key => !previousFields.includes(key));
    const target = 100 - added.length * Math.floor(100 / count);
    const retained = draft.fields.map(key => {
      const index = previousFields.indexOf(key); return index >= 0 ? Number(previousWidths[index]) || 0 : 0;
    });
    const total = retained.reduce((sum, width) => sum + width, 0);
    const candidate = retained.map((width, index) => added.includes(draft.fields[index]) ? Math.floor(100 / count)
      : Math.max(15, Math.round(total > 0 ? width * target / total : target / (count - added.length))));
    candidate[candidate.length - 1] += 100 - candidate.reduce((sum, width) => sum + width, 0);
    draft.column_widths = renderer.validWidths(candidate, count) ? candidate : renderer.balancedWidths(count);
  }
  function fieldControls() {
    fields.replaceChildren();
    const ordered = [...draft.fields, ...config.fields_available.map(field => field.id).filter(key => !draft.fields.includes(key))];
    ordered.forEach(key => {
      const row = document.createElement('div'); row.className = 'sc-field-choice';
      const label = document.createElement('label'), check = document.createElement('input');
      check.type = 'checkbox'; check.value = key; check.checked = draft.fields.includes(key);
      check.disabled = busy || (!check.checked && draft.fields.length >= 3);
      label.append(check, document.createTextNode(labelFor(key))); row.append(label);
      check.onchange = () => {
        if (busy) return;
        const previousFields = [...draft.fields], previousWidths = [...draft.column_widths];
        draft.fields = check.checked ? [...draft.fields, key] : draft.fields.filter(field => field !== key);
        updateFieldWidths(previousFields, previousWidths); fieldControls(); changed();
      };
      if (check.checked) {
        for (const [delta, title] of [[-1, 'Move up'], [1, 'Move down']]) {
          const button = document.createElement('button'); button.type = 'button'; button.className = 'btn btn-secondary';
          button.textContent = delta < 0 ? '↑' : '↓'; button.title = title; button.setAttribute('aria-label', `${title} ${labelFor(key)}`);
          const position = draft.fields.indexOf(key); button.disabled = busy || position + delta < 0 || position + delta >= draft.fields.length;
          button.onclick = () => {
            if (busy) return;
            [draft.fields[position], draft.fields[position + delta]] = [draft.fields[position + delta], draft.fields[position]];
            fieldControls(); changed();
          };
          row.append(button);
        }
      }
      fields.append(row);
    });
    widthControls();
  }
  async function choose() {
    if (busy) return;
    config = catalog.find(entry => entry.key === sub.value); if (!config) return;
    draft = copy(config); size.value = config.left_percent || ''; records = []; selectedIndex = 0;
    loaded = false; previewError = false; retry.hidden = true; status.textContent = ''; open.hidden = true; fieldControls(); redraw();
    controller?.abort(); controller = new AbortController(); const ticket = ++revision, activeController = controller;
    let timedOut = false; const timer = setTimeout(() => { timedOut = true; activeController.abort(); }, 30000);
    try {
      const response = await fetch(config.url, { credentials: 'same-origin', cache: 'no-store', signal: activeController.signal, headers: { 'X-Requested-With': 'XMLHttpRequest' } });
      if (!response.ok || response.redirected && new URL(response.url).pathname.endsWith('/login')) throw Error('The authorized preview could not be loaded. Check your session and retry.');
      const doc = new DOMParser().parseFromString(await response.text(), 'text/html'); if (ticket !== revision) return;
      const receivedConfig = renderer.readConfig(doc);
      if (!receivedConfig || receivedConfig.key !== config.key) throw Error('This response did not contain the selected authorized module. Check your session and retry.');
      const source = doc.querySelector('[data-ar-config]');
      if (source) {
        const tableConfig = JSON.parse(source.textContent), table = doc.querySelector(tableConfig.table);
        if (!table) throw Error('The module’s record list could not be loaded. Please retry.');
        records = renderer.tableRecords(table, tableConfig);
      } else records = renderer.nativeRecords(doc);
      loaded = true; redraw();
    } catch (error) {
      if (ticket !== revision || error.name === 'AbortError' && !timedOut) return;
      loaded = true; previewError = true; retry.hidden = false; redraw();
      status.textContent = timedOut ? 'The preview request timed out. Retry when the connection is available.' : error.message;
    } finally { clearTimeout(timer); }
  }
  function modules() { if (busy) return; sub.replaceChildren(...catalog.filter(entry => entry.module === module.value).map(entry => option(entry.key, entry.label))); choose(); }
  module.replaceChildren(...[...new Set(catalog.map(entry => entry.module))].map(name => option(name, name)));
  module.onchange = modules; sub.onchange = choose;
  size.onchange = () => { if (busy) return; draft.left_percent = size.value ? Number(size.value) : null; changed(); };
  async function persist(restore) {
    if (!config || busy || !restore && !validate()) return;
    busy = true; settings.disabled = true; save.disabled = reset.disabled = retry.disabled = true;
    root.setAttribute('aria-busy', 'true'); const active = config.key;
    status.textContent = restore ? 'Restoring default layout…' : 'Saving layout…';
    try {
      const url = root.dataset.saveBase.replace('__key__', encodeURIComponent(active));
      const response = await fetch(url, {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRFToken': document.querySelector('meta[name=csrf-token]')?.content || '' },
        body: JSON.stringify({ version: config.version, fields: draft.fields, column_widths: draft.column_widths, left_percent: draft.left_percent, reset: restore })
      });
      const contentType = response.headers.get('content-type') || '';
      let data = null;
      if (contentType.includes('json')) { try { data = await response.json(); } catch (_) {} }
      if (!response.ok || !data?.ok || !data.configuration) throw Error(data?.message || (response.status === 401 || response.status === 403 || response.redirected
        ? 'Your session or permissions changed. Sign in again before saving.' : `Layout could not be saved (HTTP ${response.status}). Your selections are unchanged; please retry.`));
      catalog[catalog.findIndex(entry => entry.key === active)] = data.configuration;
      if (config.key !== active) return;
      config = data.configuration; draft = copy(config); size.value = config.left_percent || '';
      status.textContent = restore ? 'Default layout restored.' : 'Layout saved for your account.'; open.href = config.url; open.hidden = false;
    } catch (error) { status.textContent = error.message; }
    finally {
      busy = false; settings.disabled = false; retry.disabled = false; root.removeAttribute('aria-busy'); fieldControls(); redraw();
    }
  }
  retry.onclick = choose; save.onclick = () => persist(false); reset.onclick = () => persist(true);
  if (catalog.length) modules();
  else { save.disabled = reset.disabled = true; settings.disabled = true; status.textContent = 'No side-card submodules are available in your current workspace.'; }
})();
