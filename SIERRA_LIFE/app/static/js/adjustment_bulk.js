(() => {
  'use strict';
  const get = id => document.getElementById('sa-bulk' + (id ? '-' + id : ''));
  const dialog = get(), open = get('open');
  if (!dialog || !open || open.dataset.bound) return;
  open.dataset.bound = '1';
  const selected = new Set();
  let items = [], size = 10, page = 0, mode, controller, failed;
  const node = (tag, value, cls) => {
    const el = document.createElement(tag);
    if (value != null) el.textContent = value;
    if (cls) el.className = cls;
    return el;
  };
  const notice = (text, error=false) => {
    get('note').textContent = text;
    get('note').classList.toggle('sa-problem', error);
  };
  function controls() {
    const browsing = mode === 'browse', posting = mode === 'posting', done = mode === 'done';
    const visible = items.slice(page*size, (page+1)*size);
    for (const key of ['all','clear','prev','next','page']) get(key).hidden = !browsing;
    get('prev').disabled = !page;
    get('next').disabled = (page+1)*size >= items.length;
    get('page').textContent = items.length ? 'Page ' + (page+1) + ' of ' + Math.ceil(items.length/size) : '';
    get('all').disabled = !items.length;
    get('clear').disabled = !selected.size;
    get('count').textContent = selected.size + ' selected';
    get('count').hidden = done || posting;
    get('post').hidden = done || posting || mode === 'loading';
    get('post').disabled = !selected.size && mode !== 'error';
    get('post').textContent = mode === 'confirm' ? 'Confirm approval (' + selected.size + ')' :
      mode === 'error' ? 'Retry' : 'Approve Selected';
    get('cancel').disabled = posting;
    get('cancel').textContent = done ? 'Close' : mode === 'confirm' ? 'Back' : 'Cancel';
    if (browsing || mode === 'confirm') {
      for (const item of visible) {
        const box = get('row-' + item.id);
        if (box) {
          box.checked = selected.has(item.id);
          box.disabled = !browsing || (Boolean(item.unavailable) && !box.checked);
        }
      }
    }
  }
  function display(data) {
    const root = get('body');
    root.replaceChildren();
    root.scrollTop = 0;
    for (const item of items.slice(page*size, (page+1)*size)) {
      const info = data.details[item.id], block = node('section'), label = node('label');
      const box = node('input');
      box.type = 'checkbox';
      box.id = 'sa-bulk-row-' + item.id;
      box.dataset.key = item.id;
      box.setAttribute('aria-label', item.reference);
      label.append(box,node('strong',item.reference));
      block.append(label);
      item.unavailable = !info || info.problem || info.review !== item.review;
      if (info) {
        label.append(node('small',info.date + ' · ' + info.requester),node('strong',info.item),node('span','Batch ' + info.batch));
        if (info.lines.length) {
          const table = node('table'), header = table.createTHead().insertRow();
          for (const heading of ['Location','Current','Change','Result','UOM']) header.append(node('th',heading));
          const tbody = table.createTBody();
          for (const ln of info.lines) {
            const row = tbody.insertRow();
            row.id = 'sa-position-' + item.id + '-' + ln.position;
            for (const cell of [ln.location,ln.current,ln.direction + ' ' + ln.quantity,ln.result,info.uom])
              row.insertCell().textContent = cell;
          }
          block.append(table);
        }
        block.append(node('p','Remarks · ' + info.remarks));
      }
      if (item.unavailable) {
        item.reason = info?.problem || 'No longer pending or eligible for this review.';
        block.append(node('p',item.reason,'sa-problem'));
      } else item.reason = '';
      root.append(block);
    }
    notice(items.length ? items.length + ' pending at opening. Select All covers every page. Changed requests are skipped.' :
      'No pending requests within your approval scope.');
    mode = 'browse';
    controls();
  }
  async function load(next, initial=false) {
    controller?.abort();
    const task = controller = new AbortController();
    mode = 'loading'; controls(); notice('Loading pending requests…');
    get('body').replaceChildren();
    try {
      const url = new URL(dialog.dataset.endpoint, location.href);
      if (!initial) for (const item of items.slice(next*size,(next+1)*size)) url.searchParams.append('id',item.id);
      const response = await fetch(url,{cache:'no-store',credentials:'same-origin',redirect:'error',
        headers:{Accept:'application/json'}, signal:task.signal,erpSkipLoading:true});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (task !== controller || !dialog.open) return;
      if (!data.ok) throw Error();
      if (initial) {
        items = data.manifest;
        size = data.page_size;
      }
      page = next;
      display(data);
    } catch (error) {
      if (task !== controller || task.signal.aborted) return;
      mode = 'error'; failed = () => load(next,initial);
      notice('Could not load this review. Check access and retry.',true); controls();
    }
  }
  async function approve() {
    const chosen = items.filter(x => selected.has(x.id));
    if (!chosen.length || mode !== 'confirm') return;
    mode = 'posting'; dialog.dataset.posting = 'true'; controls();
    get('body').replaceChildren();
    let success = 0, finished = 0;
    // Each request uses the existing decision route with its own lock and
    // transaction. Never retry a write automatically after an uncertain result.
    for (const item of chosen) {
      notice('Reviewing ' + (++finished) + ' of ' + chosen.length + '…');
      let ok = false, result = item.reason;
      if (!result) {
        try {
          const response = await fetch(item.url,{method:'POST',credentials:'same-origin',cache:'no-store',
            redirect:'error',erpSkipLoading:true,headers:{'Content-Type':'application/json',Accept:'application/json',
            'X-CSRFToken':dialog.dataset.csrf,'X-Requested-With':'XMLHttpRequest'},
            body:JSON.stringify({decision:'APPROVED',review:item.review,bulk:true})});
          if ([403,404].includes(response.status)) result = 'Skipped. Access changed or request unavailable.';
          else {
            const data = await response.json();
            ok = response.ok && data.ok && String(data.id) === item.id && data.status === 'APPROVED';
            result = ok ? 'Approved' : data.message || data.error || 'Skipped. Reopen for review.';
          }
        } catch (_) {
          result = 'Outcome unknown. Check the request before retrying.';
        }
      }
      if (ok) success++;
      get('body').append(node('p',item.reference + ' · ' + result,ok ? '' : 'sa-problem'));
    }
    delete dialog.dataset.posting;
    mode = 'done';
    notice(success + ' approved out of ' + chosen.length + ' selected. Review each outcome below.');
    controls();
    window.dispatchEvent(new CustomEvent('apex:stock-adjustment',{detail:{id:chosen[0].id}}));
  }
  open.addEventListener('click', () => {
    if (dialog.open) return;
    selected.clear(); items = []; page = 0;
    dialog.showModal(); load(0,true);
  });
  get('body').addEventListener('change', e => {
    if (mode !== 'browse' || !e.target.dataset.key) return;
    if (e.target.checked) selected.add(e.target.dataset.key); else selected.delete(e.target.dataset.key);
    controls();
  });
  get('all').onclick = () => { for (const item of items) selected.add(item.id); controls(); };
  get('clear').onclick = () => { selected.clear(); controls(); };
  get('next').onclick = () => load(page+1);
  get('prev').onclick = () => load(page-1);
  get('post').onclick = () => {
    if (mode === 'error') return failed();
    if (mode === 'confirm') return approve();
    if (mode !== 'browse' || !selected.size) return;
    mode = 'confirm';
    notice('Approve ' + selected.size + ' selected requests and post their eligible location changes?');
    controls(); get('cancel').focus();
  };
  get('cancel').onclick = () => {
    if (mode === 'confirm') {mode = 'browse';notice('Select the requests to approve.');controls();}
    else if (mode !== 'posting') dialog.close();
  };
  dialog.addEventListener('cancel',e => { if (mode === 'posting') e.preventDefault(); });
  dialog.addEventListener('close',() => { controller?.abort(); selected.clear(); items = []; get('body').replaceChildren(); });
})();
