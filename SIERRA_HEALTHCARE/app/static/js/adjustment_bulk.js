(() => {
  'use strict';
  const get = id => document.getElementById('sa-bulk' + (id ? '-' + id : ''));
  const dialog = get(), open = get('open'), root = get('body');
  if (!dialog || !open || open.dataset.bound) return;
  open.dataset.bound = '1';
  const selected = new Set();
  let items = [], size = 10, page = 0, mode, controller, retry, confirmed = [];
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
    const browsing = mode === 'browse', posting = mode === 'posting', review = mode === 'confirm';
    for (const key of ['all','clear','prev','next','page']) get(key).hidden = !browsing;
    get('prev').disabled = !page;
    get('next').disabled = (page+1)*size >= items.length;
    get('page').textContent = items.length ? 'Page ' + (page+1) + ' of ' + Math.ceil(items.length/size) : '';
    get('all').disabled = !items.length;
    get('clear').disabled = !selected.size;
    get('count').textContent = selected.size + ' selected';
    get('count').hidden = !browsing;
    get('post').hidden = posting || mode === 'loading' || mode === 'done';
    get('post').disabled = review ? !confirmed.length : mode !== 'error' && !selected.size;
    get('post').textContent = review ? 'Confirm approval (' + confirmed.length + ')' :
      mode === 'error' ? 'Retry' : mode === 'recheck' ? 'Review changed requests' : 'Approve Selected';
    get('cancel').disabled = posting;
    get('cancel').textContent = review ? 'Back' : ['done','recheck'].includes(mode) ? 'Close' : 'Cancel';
    for (const box of root.querySelectorAll('input[data-key]')) {
      box.checked = selected.has(box.dataset.key);
      box.disabled = !browsing || box.dataset.blocked === 'true';
    }
  }
  function show(item, info, selectable) {
    const block = node('section'), label = node(selectable ? 'label' : 'div',null,'sa-heading');
    const problem = info?.problem || (!info?.review ? 'No longer pending or outside your scope.' : '');
    if (selectable) {
      item.blocked = Boolean(problem);
      if (item.blocked) selected.delete(item.id);
      const box = node('input');
      box.type = 'checkbox';
      box.id = 'sa-bulk-row-' + item.id;
      box.dataset.key = item.id;
      box.dataset.blocked = String(item.blocked);
      box.setAttribute('aria-label', item.reference);
      label.append(box);
    }
    label.append(node('strong', item.reference));
    block.append(label);
    if (info) {
      label.append(node('small',info.date + ' · ' + info.requester),node('strong',info.item),node('span','Batch ' + info.batch));
      if (info.changed && !problem) block.append(node('p','Revised balances · check the current and resulting quantities.','sa-revised'));
      if (info.lines.length) {
        const table = node('table'), header = table.createTHead().insertRow();
        const headings = ['Location','Submitted','Current','Free to reduce','Change','Result','UOM'];
        for (const heading of headings) header.append(node('th',heading));
        const tbody = table.createTBody();
        for (const ln of info.lines) {
          const row = tbody.insertRow();
          row.id = 'sa-position-' + item.id + '-' + ln.position;
          const cells = [ln.location,ln.submitted,ln.current,ln.available,ln.direction + ' ' + ln.quantity,ln.result,info.uom];
          cells.forEach((value, i) => {
            const cell = row.insertCell();
            cell.dataset.label = headings[i];
            cell.append(node('span',value));
            if (!i) cell.append(node('small','Position #' + ln.position));
          });
        }
        block.append(table);
      }
      block.append(node('p','Remarks · ' + (info.remarks || '—')));
    }
    if (problem) block.append(node('p',problem,'sa-problem'));
    root.append(block);
    return !problem;
  }
  function begin() {
    controller?.abort();
    mode = 'loading'; confirmed = [];
    root.replaceChildren(); controls();
    controller = new AbortController();
    return controller;
  }
  async function read(task, group) {
    const url = new URL(dialog.dataset.endpoint,location.href);
    if (group) for (const item of group) url.searchParams.append('id',item.id);
    const response = await fetch(url,{cache:'no-store',credentials:'same-origin',redirect:'error',
      headers:{Accept:'application/json'},signal:task.signal,erpSkipLoading:true});
    if (!response.ok) throw Error();
    const data = await response.json();
    if (!data.ok || task !== controller || !dialog.open) throw Error();
    return data;
  }
  function failed(task, callback) {
    if (task !== controller || task.signal.aborted || !dialog.open) return;
    root.replaceChildren(); confirmed = []; mode = 'error'; retry = callback;
    notice('Could not load the review. Check access and retry.',true); controls();
  }
  async function load(next, initial=false) {
    const task = begin();
    notice('Loading pending requests…');
    try {
      const data = await read(task,initial ? null : items.slice(next*size,(next+1)*size));
      if (initial) { items = data.manifest; size = data.page_size; }
      page = next;
      for (const item of items.slice(page*size,(page+1)*size)) show(item,data.details[item.id],true);
      notice(items.length ? items.length + ' pending at opening. Select All covers every page.' : 'No pending requests within your approval scope.');
      mode = 'browse'; root.scrollTop = 0; controls();
    } catch (_) { failed(task,() => load(next,initial)); }
  }
  // A manifest freezes membership only. Obtain live evidence even for
  // selected pages that were never opened and show it before any write.
  async function review() {
    const chosen = items.filter(x => selected.has(x.id));
    if (!chosen.length) return;
    const task = begin();
    try {
      let revised = 0;
      for (let start = 0; start < chosen.length; start += size) {
        const group = chosen.slice(start,start+size);
        notice('Checking balances · ' + (start+group.length) + ' of ' + chosen.length);
        const data = await read(task,group);
        for (const item of group) {
          const info = data.details[item.id];
          if (!show(item,info,false)) continue;
          if (info.changed) revised++;
          confirmed.push({...item,review:info.review});
        }
      }
      root.scrollTop = 0;
      mode = 'confirm';
      notice('Review ' + confirmed.length + ' of ' + chosen.length + ' selected requests before posting.' +
        (revised ? ' Revised balances on ' + revised + '.' : '') +
        (chosen.length > confirmed.length ? ' Blocked requests will stay unposted.' : ''));
      controls(); get('cancel').focus();
    } catch (_) { failed(task,review); }
  }
  async function approve() {
    if (!confirmed.length || mode !== 'confirm') return;
    mode = 'posting'; dialog.dataset.posting = 'true'; controls();
    const group = confirmed;
    root.replaceChildren(); selected.clear();
    let success = 0, finished = 0;
    // Each POST is one transaction. Never replay an uncertain write.
    for (const item of group) {
      notice('Posting ' + (++finished) + ' of ' + group.length + '…');
      let ok = false, result;
      try {
        const response = await fetch(item.url,{method:'POST',credentials:'same-origin',cache:'no-store',
          redirect:'error',erpSkipLoading:true,headers:{'Content-Type':'application/json',Accept:'application/json',
          'X-CSRFToken':dialog.dataset.csrf,'X-Requested-With':'XMLHttpRequest'},
          body:JSON.stringify({decision:'APPROVED',review:item.review,bulk:true})});
        if ([403,404].includes(response.status)) result = 'Access changed or request unavailable.';
        else {
          const data = await response.json();
          ok = response.ok && data.ok && String(data.id) === item.id && data.status === 'APPROVED';
          result = ok ? 'Approved' : data.message || data.error || 'Reopen for review.';
          if (response.status === 409 && data.refresh_review) selected.add(item.id);
        }
      } catch (_) { result = 'Outcome unknown. Check the request before retrying.'; }
      if (ok) success++;
      root.append(node('p',item.reference + ' · ' + result,ok ? '' : 'sa-problem'));
    }
    delete dialog.dataset.posting;
    mode = selected.size ? 'recheck' : 'done';
    notice(success + ' approved out of ' + group.length + ' eligible requests.' +
      (selected.size ? ' Review the updated figures to confirm pending changes.' : ''));
    controls();
    window.dispatchEvent(new CustomEvent('apex:stock-adjustment',{detail:{id:group[0].id}}));
    if (selected.size && dialog.open) {
      // Refresh changed figures only. The operator must explicitly confirm again.
      const affected = items.filter(x => selected.has(x.id));
      const task = controller;
      try {
        for (let i=0;i<affected.length;i+=size) {
          const part = affected.slice(i,i+size);
          const data = await read(task,part);
          for (const item of part) show(item,data.details[item.id],false);
        }
      } catch (_) { /* The review button always makes a fresh read. */ }
    }
  }
  open.addEventListener('click', () => {
    if (dialog.open) return;
    selected.clear(); items = []; page = 0;
    dialog.showModal(); load(0,true);
  });
  root.addEventListener('change', e => {
    if (mode !== 'browse' || !e.target.dataset.key) return;
    if (e.target.checked) selected.add(e.target.dataset.key); else selected.delete(e.target.dataset.key);
    controls();
  });
  get('all').onclick = () => { for (const item of items) if (!item.blocked) selected.add(item.id); controls(); };
  get('clear').onclick = () => { selected.clear(); controls(); };
  get('next').onclick = () => load(page+1);
  get('prev').onclick = () => load(page-1);
  get('post').onclick = () => {
    if (mode === 'error') return retry();
    if (mode === 'confirm') return approve();
    if (mode === 'browse' || mode === 'recheck') review();
  };
  get('cancel').onclick = () => {
    if (mode === 'confirm') load(page);
    else if (mode !== 'posting') dialog.close();
  };
  dialog.addEventListener('cancel',e => { if (mode === 'posting') e.preventDefault(); });
  dialog.addEventListener('close',() => { controller?.abort(); selected.clear(); items = []; confirmed = []; root.replaceChildren(); });
})();
