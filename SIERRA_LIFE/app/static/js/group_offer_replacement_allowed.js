/* Warehouse stock response: original stock or authorized substitutions, one
   item editor, explicit batch add/delete, and a final review. BIGINT IDs and
   quantities remain strings/BigInt. Draft assembly never commits inventory. */
(() => {
  'use strict';
  const configNode = document.getElementById('groupOfferConfig');
  if (!configNode) return;
  const cfg = JSON.parse(configNode.textContent), $ = id => document.getElementById(id);
  const approvalControl = window.ApexResponseApproval.mount(cfg);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const clone = value => JSON.parse(JSON.stringify(value));
  const MAX = 9223372036854775807n;
  const num = (value, label = 'Quantity', zero = false) => {
    const raw = String(value ?? '').trim();
    if (!/^\d+$/.test(raw)) throw new Error(`${label} must be a whole number.`);
    const result = BigInt(raw);
    if (result > MAX || result < (zero ? 0n : 1n)) throw new Error(`${label} must be ${zero ? 'zero or' : ''} positive and within the supported range.`);
    return result;
  };
  const safe = value => /^\d+$/.test(String(value ?? '')) ? BigInt(String(value)) : 0n;
  const qty = item => (item?.allocations || []).reduce((sum, row) => sum + safe(row.quantity), 0n);
  const fmt = value => safe(String(value ?? 0)).toLocaleString();
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const replacementsAllowed = cfg.replacementAllowed === true;
  const supplyChoice = o => o.el.querySelector('[data-supply-method]:checked')?.value || '';
  const satisfyValue = o => o.el.querySelector('[data-satisfy]').value || lineState.get(o.id).satisfy;
  const originals = [...document.querySelectorAll('[data-original]')].map(el => ({
    id:String(el.dataset.original), item_id:String(el.dataset.itemId), line:el.dataset.line, po:el.dataset.po,
    requested:safe(el.dataset.requested), eligible:safe(el.dataset.eligible),
    item:{item_code:el.dataset.code, item_name:el.dataset.name, nupco_code:el.dataset.nupco}, el
  }));
  const byId = id => originals.find(row => row.id === String(id));
  const direct = new Map();
  let suggestions = [], suggestionEdit = null, suggestionPage = 1, suggestionSerial = 0;
  const suggestionDrafts = new Map();
  const originalAvailability = new Map(Object.entries(cfg.originalAvailability || {}).map(([id,value])=>[String(id),safe(value)]));
  let pendingAlternative = null;
  // UI-only progress is keyed by the canonical Delivery Request Line ID, not
  // by a row index or Item ID (two originals may request the same product).
  // Persisted relationships still come from the existing validated payload.
  const lineState = new Map(originals.map(o => [o.id, {satisfy:'', progress:'Pending'}]));
  const groupForLine = rid => groups.find(g => g.originals.some(o => o.request_line_id === String(rid)));
  const individual = group => Boolean(group && group.mode === 'item' && group.originals.length === 1);
  function markGroup(group, progress) {
    group?.originals.forEach(o => { lineState.get(o.request_line_id).progress = progress; });
  }
  function activateEditor(editor) {
    // Invalidate searches/stock replies that belong to an older original/item.
    searchSerial++; stockSerial++;
    const dialog = $('groupItemPicker'); if (dialog.open) dialog.close();
    active = editor;
  }
  const requiresPlanMethod = replacementsAllowed && originals.length > 1;
  let planMethod = originals.length === 1 ? 'item' : null;
  let draftControls = null;
  let groups = [], counter = 0, active = null, stage = 1, method = null, selectionGroup = null;
  let returnSelection = null; // UI-only Back snapshot, keyed by canonical original IDs.
  let busy = false, sent = false, searchPage = 1, searchSerial = 0, stockSerial = 0;
  const findGroup = uid => groups.find(group => group.uid === uid);
  const itemFrom = source => ({item_id:String(source.item_id ?? source.id),
    item:{item_code:source.item?.item_code ?? source.item_code ?? '', item_name:source.item?.item_name ?? source.item_name ?? '', nupco_code:source.item?.nupco_code ?? source.nupco_code ?? ''},
    allocations:(source.allocations || []).map(row => ({...row, allocation_id:String(row.allocation_id), quantity:String(row.quantity)})), stock:null});
  const fail = message => {
    $('groupError').textContent = message || ''; $('groupError').hidden = !message;
    if (message) $('groupError').scrollIntoView({block:'nearest'});
  };
  const api = async (url, options = {}) => {
    const response = await fetch(url, {credentials:'same-origin', ...options, headers:{Accept:'application/json','X-CSRFToken':csrf,...options.headers}});
    if (!(response.headers.get('content-type') || '').includes('application/json')) throw new Error('Your session may have expired. Keep your edits here, sign in in another tab, and retry.');
    const data = await response.json();
    if (!response.ok || data.ok === false) throw new Error(data.error || data.message || 'The request could not be completed. Your edits have been retained.');
    return data;
  };
  const allItems = () => [...direct.values(), ...groups.flatMap(group => group.items)];
  const replacementCoverage = (rid, except = null) => groups.filter(g => g.uid !== except).flatMap(g => g.originals).filter(o => o.request_line_id === rid).reduce((sum,o) => sum + safe(o.qty_to_satisfy), 0n);
  const reservedExcept = (sourceId, item) => allItems().filter(other => other !== item && !(active?.draft === item && other === active.savedItem))
    .flatMap(other => other.allocations).filter(row => row.allocation_id === String(sourceId)).reduce((sum,row) => sum + safe(row.quantity), 0n);
  const trash = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 10v7M14 10v7"/></svg>';
  const originalLabel = rid => `PO: ${byId(rid)?.po || '—'}\nLine: ${byId(rid)?.line || '—'}\n${byId(rid)?.item.item_code || rid}`;
  const poIdentity = rid => `<span class="drq-po">PO: ${esc(byId(rid)?.po || '—')}</span><small class="drq-line">Line: ${esc(byId(rid)?.line || '—')}</small>`;
  const pendingEdit = () => Boolean(active?.dirty);
  function clearLineSelection(rid, asUnable=false) {
    const original=byId(rid);if(!original)return;
    const affected=groups.filter(group=>group.originals.some(row=>row.request_line_id===rid));
    const affectedIds=new Set(affected.map(group=>group.uid));
    direct.delete(rid);groups=groups.filter(group=>!affectedIds.has(group.uid));
    suggestions=suggestions.filter(row=>row.request_line_id!==rid);
    for(const key of suggestionDrafts.keys())if(key.startsWith(`${rid}:`))suggestionDrafts.delete(key);
    if(active?.rid===rid||affectedIds.has(active?.groupUid))activateEditor(null);
    if(affectedIds.has(selectionGroup)){method=null;selectionGroup=null;}
    if(returnSelection?.rows.some(row=>row.id===rid))returnSelection=null;
    if(pendingAlternative?.rid===rid)pendingAlternative=null;
    affected.forEach(group=>group.originals.forEach(row=>{lineState.get(row.request_line_id).progress='Pending';}));
    original.el.querySelector('[data-original-check]').checked=false;
    const satisfy=original.el.querySelector('[data-satisfy]');if(satisfy)satisfy.value='';
    lineState.set(rid,{satisfy:'',progress:asUnable?'Completed':'Pending'});
    original.el.querySelectorAll('[data-supply-method]').forEach(input=>input.checked=false);
    original.el.querySelector('[data-unable]').checked=asUnable;
    if(!asUnable)original.el.querySelector('[data-unable-reason]').value='';
    renderDraft();refreshOriginals();updateSummary();if(stage===2)renderPicker();updateSequence();
    if(affected.some(group=>group.originals.length>1))fail('The shared replacement basket was cleared because its original coverage changed. Independent item drafts are retained; prepare a new basket for the remaining group items.');
    saveDraft();
  }
  function canSwitch() {
    if (pendingEdit()) { fail('Add the current item to the response, or discard its changes, before editing another item.'); return false; }
    return true;
  }
  function setStage(next) {
    if(requiresPlanMethod&&!planMethod)next=1;
    stage = next;
    $('originalStep').hidden = next !== 1; $('replacementStep').hidden = next !== 2; $('reviewStep').hidden = next !== 3;
    $('draftResponse').hidden = next !== 2; $('reviewResponse').hidden = next === 3;
    $('backWorkflow').hidden = next !== 1;
    $('downloadDraftSummary').hidden = next !== 3; $('submitGroupOffer').hidden = next !== 3; $('backToEdit').hidden = next !== 3;
    [$('groupStepLabel'),$('replacementStepLabel'),$('reviewStepLabel')].forEach((el,index) => {
      if (index + 1 === next) el.setAttribute('aria-current','step'); else el.removeAttribute('aria-current');
    });
    refreshOriginals(); renderDraft(); updateSummary();
    if (next === 2) { refreshPlanNavigation(); renderPicker(); }
    updateSequence();
    enforcePlanChoice();
    if (next === 3) {
      try { approvalControl.preview(payload()); } catch (error) { approvalControl.invalidate(); fail(error.message); }
    } else approvalControl.invalidate();
  }
  function enforcePlanChoice(){
    const blocked=requiresPlanMethod&&!planMethod;
    $('deliveryPlanWork').hidden=blocked;
    if(blocked){$('replacementMethod').hidden=false;$('reviewResponse').disabled=true;}
    document.querySelectorAll('[data-aw-original]').forEach(button=>button.disabled=blocked);
    if($('startReplacements'))$('startReplacements').hidden=blocked;
    return !blocked;
  }
  function updateSummary() {
    const itemCount = allItems().length;
    const covered = originals.filter(o => qty(direct.get(o.id)) + replacementCoverage(o.id) > 0n).length;
    $('offerSummary').textContent = `${covered} of ${originals.length} original lines covered/proposed · ${itemCount} stock item${itemCount === 1 ? '' : 's'} added · ${suggestions.length} suggestion${suggestions.length === 1 ? '' : 's'} (no stock committed)`;
    $('groupSummary').textContent = active?.kind === 'replacement' ? 'Add this item, then choose the next replacement. Added items remain in the draft below.' : 'Original coverage is calculated from selected batch quantities.';
  }
  function refreshOriginals() {
    document.querySelectorAll('[data-replacement-column]').forEach(el => el.hidden = !replacementsAllowed);
    $('replacementSelection').hidden = !method || originals.length === 1; $('continueGroup').hidden = false;
    $('selectOriginals').hidden = method !== 'group';
    $('selectionHeading').textContent = method === 'group' ? 'Select Original Items for Group Replacement' : 'Select Original Item for Replacement';
    $('resumeStock').hidden = !active;
    originals.forEach(o => {
      const original = qty(direct.get(o.id)), replacement = replacementCoverage(o.id);
      const outside = replacementCoverage(o.id, selectionGroup);
      const check = o.el.querySelector('[data-original-check]'), unable = o.el.querySelector('[data-unable]');
      const editing = findGroup(selectionGroup);
      // Editing A's quantity must never reassign A's saved stock basket to B.
      const otherOriginal = method === 'item' && editing && !editing.originals.some(row => row.request_line_id === o.id);
      check.disabled = method ? Boolean(otherOriginal || outside > 0n || unable.checked || o.eligible - original <= 0n) : Boolean(unable.checked || (o.eligible <= 0n && !direct.has(o.id) && !groupForLine(o.id)));
      if (check.disabled) check.checked = false;
      const input = o.el.querySelector('[data-satisfy]'); input.disabled = unable.checked || (originals.length > 1 && !check.checked);
      unable.disabled = false;
      o.el.querySelector('[data-supply-choices]').hidden = planMethod === 'group';
      o.el.querySelectorAll('[data-supply-method]').forEach(radio=>radio.disabled=unable.checked);
      if(!input.value && groupForLine(o.id))input.value=lineState.get(o.id).satisfy;
      o.el.querySelector('[data-unable-reason]').hidden = !unable.checked;
      const remaining = o.eligible - original - replacement;
      const stockStatus=o.el.querySelector('[data-original-stock-status]');
      if(stockStatus) stockStatus.textContent=originalAvailability.has(o.id) ? (originalAvailability.get(o.id)===0n ? 'Original Stock: Not Available' : `Original Stock Available: ${fmt(originalAvailability.get(o.id))}`) : '';
      o.el.querySelector('[data-draft-coverage]').textContent = original || replacement ? `Original ${fmt(original)} · Replacement proposed ${fmt(replacement)} · Uncovered ${fmt(remaining > 0n ? remaining : 0n)}` : 'No draft stock';
      const group = groupForLine(o.id), status = o.el.querySelector('[data-original-progress]');
      const hasUnable = unable.checked && Boolean(o.el.querySelector('[data-unable-reason]').value.trim());
      const progress = group ? lineState.get(o.id).progress : (original > 0n || hasUnable ? 'Completed' : check.checked || active?.rid === o.id ? 'In Progress' : 'Pending');
      status.textContent = progress; status.dataset.status = progress;

    });
  }
  function clearSelection() {
    originals.forEach(o => { o.el.querySelector('[data-original-check]').checked = false; o.el.querySelector('[data-satisfy]').value = ''; });
  }
  function rememberSelection() {
    if (!method) return;
    returnSelection = {method, groupUid:selectionGroup, rows:originals.map(o => ({
      id:o.id, checked:o.el.querySelector('[data-original-check]').checked,
      satisfy:o.el.querySelector('[data-satisfy]').value
    }))};
  }
  function leaveSelection() {
    rememberSelection(); method = null; selectionGroup = null; clearSelection();
    refreshOriginals(); $('replacementMethod').hidden = originals.length <= 1;
    fail(''); saveDraft();
  }
  function chooseMethod(value, group = null, resume = true) {
    if(!['item','group'].includes(value))return;
    if(!planMethod)$('reviewResponse').disabled=false;
    if(requiresPlanMethod&&!planMethod&&active){planMethod=value;$('replacementMethod').hidden=true;setStage(2);saveDraft();return;}
    planMethod=value;
    const previous = !group && resume && returnSelection?.method === value ? returnSelection : null;
    const editing = group || (previous?.groupUid ? findGroup(previous.groupUid) : null);
    const sameEditor = previous && editing && active?.kind === 'replacement' && active.groupUid === editing.uid;
    // Back through the method chooser must retain an unfinished basket. Only
    // an intentional switch to another basket needs the existing discard guard.
    if (!sameEditor && !canSwitch()) return;
    if (!sameEditor) activateEditor(null);
    method = value; selectionGroup = editing?.uid || null; $('replacementMethod').hidden = true;
    clearSelection();
    originals.forEach(o => { o.el.querySelector('[data-satisfy]').value = lineState.get(o.id).satisfy; });
    if (editing) markGroup(editing, 'In Progress');
    if (previous) previous.rows.forEach(row => {
      const o = byId(row.id); if (!o) return;
      o.el.querySelector('[data-original-check]').checked = Boolean(row.checked);
      o.el.querySelector('[data-satisfy]').value = row.satisfy;
    });
    else if (editing) editing.originals.forEach(row => {
      const o = byId(row.request_line_id); o.el.querySelector('[data-original-check]').checked = true; o.el.querySelector('[data-satisfy]').value = row.qty_to_satisfy;
    });
    else if (originals.length === 1 && !groupForLine(originals[0].id) && supplyChoice(originals[0])) originals[0].el.querySelector('[data-original-check]').checked = true;
    if(editing)editing.originals.forEach(row=>{const radio=byId(row.request_line_id).el.querySelector('[data-supply-method][value="replacement"]');if(radio)radio.checked=true;});
    returnSelection = null;
    setStage(1); fail('');
    originals.find(o => o.el.querySelector('[data-original-check]').checked)?.el.querySelector('[data-satisfy]').focus();
  }
  $('startReplacements')?.addEventListener('click', () => {
    if (!replacementsAllowed) return;
    const existingSingle = originals.length === 1 ? groupForLine(originals[0].id) : null;
    const sameSingle = existingSingle && active?.kind === 'replacement' && active.groupUid === existingSingle.uid;
    if (!returnSelection && !sameSingle && !canSwitch()) return;
    if (originals.length === 1) rememberSelection();
    method = null; selectionGroup = null; clearSelection(); refreshOriginals(); fail('');
    if (originals.length === 1) {
      const group = groupForLine(originals[0].id);
      const selected = returnSelection?.rows.find(row => row.id === originals[0].id);
      const unchanged = !selected || (selected.checked && selected.satisfy.trim() === String(group?.originals[0]?.qty_to_satisfy));
      if (group && unchanged) {
        returnSelection = null;
        if (sameSingle && active.draft) { setStage(2); fail(''); }
        else openReplacement(group, group.items[0] || null);
      } else chooseMethod('item');
    } else $('replacementMethod').hidden = false;
  });
  $('itemMethod').onclick = () => chooseMethod('item');
  $('groupMethod').onclick = () => chooseMethod('group');
  $('cancelMethod').onclick = () => { if(requiresPlanMethod&&!planMethod){saveDraft();location.assign(cfg.detailsUrl);return;}$('replacementMethod').hidden = true; saveDraft(); };
  $('cancelSelection').onclick = leaveSelection;
  $('selectOriginals').onclick = () => { originals.forEach(o => { const input = o.el.querySelector('[data-original-check]'); if (!input.disabled) input.checked = true; }); refreshOriginals(); };
  $('clearOriginals').onclick = () => { clearSelection(); refreshOriginals(); };
  originals.forEach(o => {
    o.el.querySelector('[data-original-check]').onchange = event => {
      if (method === 'item' && event.target.checked) originals.filter(other => other !== o).forEach(other => other.el.querySelector('[data-original-check]').checked = false);
      refreshOriginals(); fail('');
    };
    o.el.querySelector('[data-satisfy]').oninput = event => { lineState.get(o.id).satisfy = event.target.value; };
    o.el.querySelector('[data-unable]').onchange = event => {if(event.target.checked)clearLineSelection(o.id,true);refreshOriginals();updateSummary();updateSequence();if(event.target.checked)o.el.querySelector('[data-unable-reason]').focus();};
    o.el.querySelectorAll('[data-supply-method]').forEach(radio=>radio.onchange=()=>{
      const amount=o.el.querySelector('[data-satisfy]').value;
      clearLineSelection(o.id);radio.checked=true;o.el.querySelector('[data-original-check]').checked=true;
      o.el.querySelector('[data-satisfy]').value=amount;lineState.get(o.id).satisfy=amount;
      method='item';if(originals.length===1)planMethod='item';refreshOriginals();fail('');saveDraft();
    });
    o.el.querySelector('[data-unable-reason]').oninput = () => { refreshOriginals(); updateSequence(); };

  });
  $('continueGroup').onclick = () => {
    if(!enforcePlanChoice())return;
    try {
      if(originals.every(o=>o.el.querySelector('[data-unable]').checked)){method=null;reviewResponse();return;}
      if(planMethod !== 'group') {
        const selected=originals.filter(o=>o.el.querySelector('[data-original-check]').checked);
        if(!selected.length)throw new Error('Choose Original Item or Replacement Item for the requested line.');
        if(selected.length>1)throw new Error('Select one requested line for Item-by-Item processing.');
        const o=selected[0], choice=supplyChoice(o);
        if(!choice&&!groupForLine(o.id)&&!direct.has(o.id))throw new Error('Choose Original Item or Replacement Item. Neither option is selected automatically.');
        const amount=num(satisfyValue(o),`${o.item.item_name}: Quantity to Satisfy`);
        if(amount>o.eligible)throw new Error('Quantity to Satisfy exceeds the eligible requested quantity.');
        if(choice==='original'){openOriginal(o.id);return;}
        method='item';
      }
      if (!method) {
        const selected = originals.filter(o => o.el.querySelector('[data-original-check]').checked);
        if (!selected.length) throw new Error('Select a requested item, or review the Unable to Supply response.');
        if (active && selected.some(o => active.rid === o.id || findGroup(active.groupUid)?.originals.some(r => r.request_line_id === o.id))) { setStage(2); fail(''); return; }
        const first = selected[0], group = groupForLine(first.id);
        if (group && !direct.has(first.id)) openReplacement(group, group.items[0] || null);
        else openOriginal(first.id);
        return;
      }
      if (!replacementsAllowed) throw new Error('Replacement is not authorized for this request.');
      if (pendingEdit() && active?.groupUid !== selectionGroup) { canSwitch(); return; }
      const selected = originals.filter(o => o.el.querySelector('[data-original-check]').checked);
      if (!selected.length || (method === 'item' && selected.length !== 1)) throw new Error(method === 'item' ? 'Select one original item.' : 'Select at least one original item.');
      const entries = selected.map(o => {
        const amount = num(o.el.querySelector('[data-satisfy]').value, `${o.item.item_name}: Quantity to Satisfy`);
        if (amount + qty(direct.get(o.id)) + replacementCoverage(o.id, selectionGroup) > o.eligible) throw new Error(`${o.item.item_name}: Quantity to Satisfy exceeds the uncovered eligible requirement.`);
        return {request_line_id:o.id, qty_to_satisfy:String(amount)};
      });
      let group = findGroup(selectionGroup);
      if (!group) {
        if (entries.some(row => groupForLine(row.request_line_id))) throw new Error('This original already has a replacement proposal. Use Edit to reopen it.');
        group = {uid:method === 'item' ? `line:${entries[0].request_line_id}` : `g${++counter}`, mode:method, originals:entries, items:[]}; groups.push(group);
      } else {
        if (individual(group) && (entries.length !== 1 || entries[0].request_line_id !== group.originals[0].request_line_id)) throw new Error('Edit this original quantity only. Use Next Original Item to prepare a different original.');
        group.originals = entries;
      }
      entries.forEach(row => { lineState.get(row.request_line_id).satisfy = row.qty_to_satisfy; });
      markGroup(group, 'In Progress');
      method = null; selectionGroup = null; clearSelection();
      if (active?.groupUid !== group.uid) activateEditor({kind:'replacement', groupUid:group.uid, draft:null, savedItem:null, dirty:false, inputs:{}, loading:false});
      setStage(2); fail('');
      if(pendingAlternative && group.originals.length===1 && group.originals[0].request_line_id===pendingAlternative.rid) {
        const candidate=pendingAlternative.item;pendingAlternative=null;
        activateEditor({kind:'replacement',groupUid:group.uid,draft:itemFrom(candidate),savedItem:null,dirty:true,inputs:{},loading:false});
        renderPicker();loadStock();saveDraft();
      }
    } catch (error) { fail(error.message); }
  };
  function openOriginal(rid) {
    if(!enforcePlanChoice())return;
    if (!canSwitch()) return;
    const o = byId(rid), existing = direct.get(rid);
    if(!o)return;
    const amount=num(satisfyValue(o)||String(qty(existing)),`${o.item.item_name}: Quantity to Satisfy`);
    if(amount>o.eligible)return fail('Quantity to Satisfy exceeds the eligible requested quantity.');
    o.el.querySelector('[data-supply-method][value="original"]').checked=true;
    o.el.querySelector('[data-original-check]').checked=true;
    o.el.querySelector('[data-satisfy]').value=String(amount);lineState.get(o.id).satisfy=String(amount);
    activateEditor({kind:'original', rid, draft:existing ? itemFrom(existing) : itemFrom({item_id:o.item_id,item:o.item}), savedItem:existing || null, dirty:false, inputs:{}, loading:false});
    method = null; selectionGroup = null; $('replacementMethod').hidden = true;
    setStage(2); fail(''); loadStock();
  }
  function openReplacement(group, item = null, search = false) {
    if(!enforcePlanChoice())return;
    if (!group || !canSwitch()) return;
    activateEditor({kind:'replacement', groupUid:group.uid, draft:item ? itemFrom(item) : null, savedItem:item, dirty:false, inputs:{}, loading:false});
    markGroup(group, 'In Progress');
    method = null; selectionGroup = null; $('replacementMethod').hidden = true; setStage(2); fail('');
    if (item) loadStock(); else if (search) openItemSearch();
  }
  function nextUnhandled(group) {
    const current = group?.originals[0]?.request_line_id;
    const candidates = originals.filter(o => {
      if (o.id === current || o.eligible <= 0n) return false;
      if (direct.has(o.id)) return false;
      if (o.el.querySelector('[data-unable]').checked && o.el.querySelector('[data-unable-reason]').value.trim()) return false;
      const existing = groupForLine(o.id);
      return !existing || (individual(existing) && lineState.get(o.id).progress !== 'Completed');
    });
    // Display order chooses the next candidate, but every selection and draft
    // lookup below uses its canonical ID. Wrap only to still-unhandled lines.
    const currentIndex = originals.findIndex(o => o.id === current);
    return candidates.find(o => originals.indexOf(o) > currentIndex) || candidates[0];
  }
  function refreshPlanNavigation() {
    const select = $('planOriginalSelect');
    const rid = active?.rid || findGroup(active?.groupUid)?.originals[0]?.request_line_id || select.value;
    select.replaceChildren();
    originals.forEach(o => {
      const option = document.createElement('option'); option.value = o.id;
      option.textContent = `${o.item.item_name} · PO ${o.po || '—'} · Line ${o.line}`;
      option.selected = o.id === rid; select.append(option);
    });
    refreshPlanActions();
  }
  function refreshPlanActions() {
    const o = byId($('planOriginalSelect').value); if (!o) return;
    const supply = $('planSupplyOriginal');
    supply.textContent = direct.has(o.id) ? 'Edit Original Stock' : 'Supply Original Item';
    supply.disabled = o.el.querySelector('[data-unable]').checked || (!direct.has(o.id) && o.eligible - replacementCoverage(o.id) <= 0n);
    $('planEditReplacement').hidden = !groupForLine(o.id);
  }
  $('planOriginalSelect').onchange = refreshPlanActions;
  $('planSupplyOriginal').onclick = () => {try{openOriginal($('planOriginalSelect').value);}catch(error){setStage(1);fail(error.message);}};
  $('planEditReplacement').onclick = () => { const group = groupForLine($('planOriginalSelect').value); if (group) openReplacement(group, group.items[0] || null); };
  function updateSequence() {
    if (stage === 2) refreshPlanActions();
    const group = active?.kind === 'replacement' ? findGroup(active.groupUid) : null;
    const button = $('nextOriginalItem'); button.hidden = stage !== 2 || !individual(group);
    button.textContent = group && nextUnhandled(group) ? 'Next Original Item →' : 'Continue to Review →';
    button.disabled = !group?.items.length || Boolean(active?.loading);
    if (stage === 2 && individual(group)) $('groupSummary').textContent = 'Add more replacements for this original, or continue to the next original item.';
  }
  $('nextOriginalItem').onclick = () => {
    try {
      const group = active?.kind === 'replacement' ? findGroup(active.groupUid) : null;
      if (!individual(group) || !canSwitch()) return;
      if (!group.items.length) throw new Error('Add at least one replacement item for this original.');
      group.items.forEach(validateItem);
      markGroup(group, 'Completed');
      const next = nextUnhandled(group);
      if (!next) { reviewResponse(); return; }
      const existing = groupForLine(next.id);
      if (existing) {
        openReplacement(existing);
      } else {
        chooseMethod('item', null, false);
        next.el.querySelector('[data-original-check]').checked = true;
        next.el.querySelector('[data-satisfy]').value = lineState.get(next.id).satisfy;
        refreshOriginals();
        next.el.scrollIntoView({block:'center'}); next.el.querySelector('[data-satisfy]').focus();
      }
    } catch (error) { fail(error.message); }
  };
  $('resumeStock').onclick = () => { setStage(2); fail(''); };
  $('backOriginals').onclick = () => {
    if(active?.kind==='replacement') {
      const group=findGroup(active.groupUid); method=group.mode; selectionGroup=group.uid; clearSelection();
      group.originals.forEach(r=>{const o=byId(r.request_line_id);o.el.querySelector('[data-original-check]').checked=true;o.el.querySelector('[data-satisfy]').value=r.qty_to_satisfy;});
    }
    setStage(1);fail('');saveDraft();
  };
  $('backToEdit').onclick = () => { setStage(2); fail(''); };
  $('backWorkflow').onclick = () => {
    saveDraft();location.assign(cfg.detailsUrl);
  };
  $('cancelStockEdit').onclick = () => {
    if (!active) return;
    const rid=active.rid||findGroup(active.groupUid)?.originals[0]?.request_line_id;
    if(rid)clearLineSelection(rid);setStage(1);
  };
  const sourceText = source => `${source.batch || 'Batch'} / ${source.location || source.location_name || 'Location'}`;
  async function loadStock() {
    if (!active?.draft) return;
    const owner = active, serial = ++stockSerial, item = active.draft;
    const rid = owner.kind === 'original' ? owner.rid : findGroup(owner.groupUid)?.originals[0]?.request_line_id;
    if (!rid) return;
    owner.loading = true; owner.loadError = ''; renderPicker();
    try {
      const url = new URL(cfg.stockUrl, location.origin); url.searchParams.set('request_line_id', rid); url.searchParams.set('item_id', item.item_id);
      const data = await api(url);
      if (active !== owner || serial !== stockSerial) return;
      item.stock = (data.results || []).map(row => ({...row, allocation_id:String(row.allocation_id), inventory_id:String(row.inventory_id), location_id:String(row.location_id), available_qty:String(row.available_qty)}));
      if(owner.kind==='original') {
        originalAvailability.set(owner.rid,item.stock.reduce((sum,row)=>sum+safe(row.available_qty),0n));
        refreshOriginals();
      }
    } catch (error) { if (active === owner) owner.loadError = error.message; }
    finally { if (active === owner && serial === stockSerial) { owner.loading = false; renderPicker(); } }
  }
  function renderPicker() {
    const host = $('replacementRows'); host.replaceChildren();
    $('originalChips').replaceChildren();
    $('chooseStockItem').hidden = !active || active.kind !== 'replacement' || Boolean(active.savedItem);
    $('chooseStockItem').textContent = 'Choose Replacement Item';
    updateSequence();
    $('cancelStockEdit').hidden = !active;
    $('addStockToResponse').disabled = !active?.draft || Boolean(active.loading);
    $('addStockToResponse').textContent = active?.savedItem ? 'Update Response Item' : 'Add to Response';
    if (!active) { $('stockMode').textContent = 'Stock added'; host.innerHTML = '<p class="stock-empty">Choose another original item, or continue to Review &amp; Send.</p>'; return; }
    const group = active.kind === 'replacement' ? findGroup(active.groupUid) : null;
    $('stockMode').textContent = active.kind === 'original' ? 'Supply Original Item' : 'Propose Delivery Plan';
    $('originalChips').innerHTML = active.kind === 'original' ? `<span><strong>${esc(byId(active.rid).item.item_name)}</strong>${poIdentity(active.rid)}Requested ${fmt(byId(active.rid).requested)} · Eligible ${fmt(byId(active.rid).eligible)}</span>` :
      (group?.originals || []).map(row => `<span><strong>${esc(byId(row.request_line_id).item.item_name)}</strong>${poIdentity(row.request_line_id)}Quantity to Satisfy: <b>${fmt(row.qty_to_satisfy)}</b></span>`).join('');
    if (!active.draft) { host.innerHTML = '<p class="stock-empty">Choose one replacement item, select its batches, then Add to Response.</p>'; return; }
    const item = active.draft;
    host.innerHTML = `<div class="transfer-three-column-selector delivery-offer-three-card-selector group-three-card">
      <section class="transfer-stock-column"><div class="transfer-column-head"><h3><span class="transfer-column-number">1</span> Item</h3></div><div class="group-card-body"><strong>${esc(item.item.item_name)}</strong><span class="mono">${esc(item.item.item_code)}</span><small>NUPCO ${esc(item.item.nupco_code || '—')}</small><p>Eligible available <strong data-available>${item.stock ? fmt(item.stock.reduce((sum,row) => sum + safe(row.available_qty),0n)) : '—'}</strong></p><button type="button" class="btn btn-ghost btn-small" data-refresh-stock ${active.loading ? 'disabled' : ''}>Refresh Stock</button><small data-stock-status role="status">${esc(active.loading ? 'Loading eligible stock…' : active.loadError || '')}</small></div></section>
      <section class="transfer-stock-column"><div class="transfer-column-head"><h3><span class="transfer-column-number">2</span> Available Batches</h3></div><div class="group-card-body" data-batches></div></section>
      <section class="transfer-stock-column"><div class="transfer-column-head"><h3><span class="transfer-column-number">3</span> Locations &amp; Quantity</h3></div><div class="group-card-body" data-locations></div><div class="group-quantity-total"><span>${active.kind === 'original' ? 'Original Stock Covered' : 'Replacement Quantity'}</span><strong data-replacement-total>${fmt(qty(item))}</strong></div></section>
     </div>`;
    host.querySelector('[data-refresh-stock]').onclick = loadStock;
    if(active.kind==='original' && item.stock && !active.loading && !active.loadError) {
      const original=byId(active.rid), available=item.stock.reduce((sum,row)=>sum+safe(row.available_qty),0n);
      // Current editor replaces, rather than adds to, the saved original basket.
      const selected=qty(item), remaining=original.eligible-selected-replacementCoverage(original.id);
      if(available < original.eligible || (selected>0n && remaining>0n)) {
        const note=document.createElement('p');note.className='proposal-warning';note.textContent=available===0n?'Original Stock: Not Available':'Original Stock: Partial / Uncovered Requirement';
        const card=host.querySelector('.group-card-body');card.append(note);
        const unable=document.createElement('button');unable.type='button';unable.className='btn btn-ghost btn-small';unable.textContent='Unable to Supply';
        unable.onclick=()=>{clearLineSelection(original.id,true);setStage(1);original.el.querySelector('[data-unable-reason]').focus();};card.append(unable);
        if(replacementsAllowed && remaining>0n){const button=document.createElement('button');button.type='button';button.className='btn btn-secondary btn-small';button.dataset.suggestReplacementStock='';button.textContent='Propose Delivery Plan';button.onclick=()=>openSuggestion(original.id);card.append(button);}
      }
    }
    const batchHost = host.querySelector('[data-batches]');
    (item.stock || []).forEach(source => {
      const chosen = item.allocations.some(row => row.allocation_id === source.allocation_id);
      const available = safe(source.available_qty) - reservedExcept(source.allocation_id, item);
      const row = document.createElement('div'); row.className = 'stock-batch-option';
      row.innerHTML = `<span><strong>${esc(source.batch || 'Batch')}</strong><small>MFG ${esc(source.mfg_date || source.manufacture_date || '—')}</small><small>EXP ${esc(source.expiry || source.exp_date || '—')}</small><small>${esc(source.location || source.location_name || '')}</small><small>${fmt(available > 0n ? available : 0n)} available for this item</small></span><input type="text" inputmode="numeric" pattern="[0-9]*" placeholder="Quantity" value="${esc(active.inputs[source.allocation_id] || '')}" aria-label="Quantity to select ${esc(sourceText(source))}" ${chosen || available <= 0n || active.loading ? 'disabled' : ''}><button type="button" class="btn btn-secondary" data-add-batch="${esc(source.allocation_id)}" aria-label="Add batch ${esc(sourceText(source))}" ${chosen || available <= 0n || active.loading ? 'disabled' : ''}>+</button>`;
      row.querySelector('input').oninput = event => { active.inputs[source.allocation_id] = event.target.value; active.dirty = true; };
      row.querySelector('button').onclick = () => {
        try {
          const amount = num(active.inputs[source.allocation_id], 'Batch quantity');
          if (amount > available) throw new Error('Selected batch quantity exceeds eligible stock after the other draft selections.');
          if (item.allocations.some(a => a.allocation_id === source.allocation_id)) throw new Error('This source is already selected. Edit its quantity in the selected-batches table.');
          item.allocations.push({...source, quantity:String(amount)}); delete active.inputs[source.allocation_id]; active.dirty = true;
          renderPicker(); fail('');
        } catch (error) { fail(error.message); }
      };
      batchHost.append(row);
    });
    if (!item.stock?.length) batchHost.innerHTML = `<p class="stock-empty">${active.loading ? 'Loading…' : item.stock ? 'No eligible stock is available. Choose another item or record Unable to Supply.' : 'Refresh Stock to load eligible batches.'}</p>`;
    const selectedHost = host.querySelector('[data-locations]');
    selectedHost.innerHTML = '<table class="stock-selected-table" data-layout-key="delivery_requests.replacement_selected_batches" data-layout-defaults="source" data-layout-module="Delivery Requests" data-layout-label="Warehouse Response · Replacement Selected Batches" data-layout-permissions="warehouse_delivery_requests" data-layout-workspaces="life" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;delivery_requests/group_offer_replacement_allowed.html&quot;,&quot;blueprint&quot;:&quot;delivery_requests&quot;,&quot;endpoint&quot;:&quot;delivery_requests.edit_stock_response&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#replacementRows&quot;,&quot;row_template&quot;:&quot;delivery_requests.replacement_selected_batches&quot;}" data-layout-access-rules="[[&quot;warehouse_delivery_requests&quot;,&quot;edit&quot;]]"><thead><tr><th data-layout-column="batch_location" data-layout-label="Batch / Location" data-layout-required="true" data-layout-fixed="true">Batch / Location</th><th data-layout-column="mfg" data-layout-label="MFG" data-layout-required="true" data-layout-fixed="true">MFG</th><th data-layout-column="exp" data-layout-label="EXP" data-layout-required="true" data-layout-fixed="true">EXP</th><th data-layout-column="selected_qty" data-layout-label="Selected Quantity" data-layout-required="true" data-layout-fixed="true">Selected Quantity</th><th data-layout-column="action" data-layout-label="Action" data-layout-required="true" data-layout-fixed="true">Action</th></tr></thead><tbody></tbody></table>';
    const tbody = selectedHost.querySelector('tbody');
    item.allocations.forEach(source => {
      const missing = item.stock && !item.stock.some(row => row.allocation_id === source.allocation_id);
      const row = document.createElement('tr'); if (missing) row.className = 'stock-source-missing';
      /* apex-table-row: delivery_requests.replacement_selected_batches */ row.innerHTML = `<td><strong>${esc(source.batch || 'Batch')}</strong><small>${esc(source.location || source.location_name || 'Saved location')}</small>${missing ? '<small>No longer eligible</small>' : ''}</td><td>${esc(source.mfg_date || source.manufacture_date || '—')}</td><td>${esc(source.expiry || source.exp_date || '—')}</td><td><input type="text" inputmode="numeric" pattern="[0-9]*" value="${esc(source.quantity)}" aria-label="Selected quantity ${esc(sourceText(source))}" data-selected-source="${esc(source.allocation_id)}"></td><td><button type="button" class="btn btn-ghost stock-delete" data-delete-batch="${esc(source.allocation_id)}" aria-label="Delete selected batch ${esc(sourceText(source))}">${trash}</button></td>`;
      row.querySelector('input').oninput = event => {
        source.quantity = event.target.value.trim(); active.dirty = true;
        let invalid = false;
        try {
          const amount = num(source.quantity, 'Selected quantity');
          const live = item.stock?.find(a => a.allocation_id === source.allocation_id);
          if (item.stock && (!live || amount + reservedExcept(source.allocation_id,item) > safe(live.available_qty))) invalid = true;
        } catch (_) { invalid = true; }
        event.target.classList.toggle('stock-quantity-error',invalid); event.target.setAttribute('aria-invalid',String(invalid));
        host.querySelector('[data-replacement-total]').textContent = fmt(qty(item));
      };
      row.querySelector('button').onclick = () => { item.allocations = item.allocations.filter(a => a !== source); active.dirty = true; renderPicker(); fail(''); };
      tbody.append(row);
    });
    if (!item.allocations.length) tbody.innerHTML = '<tr><td colspan="5">Use + to add a batch quantity.</td></tr>';
  }
  function validateItem(item) {
    if (!item || !item.allocations.length) throw new Error('Select at least one batch using the + button.');
    const seen = new Set(); let total = 0n;
    for (const source of item.allocations) {
      if (seen.has(source.allocation_id)) throw new Error('A Batch / Location source is duplicated.');
      seen.add(source.allocation_id); const amount = num(source.quantity, 'Selected batch quantity'); total += amount;
      const live = item.stock?.find(row => row.allocation_id === source.allocation_id);
      if (item.stock && !live) throw new Error(`${sourceText(source)} is no longer eligible. Delete it and select another source.`);
      if (live && amount + reservedExcept(source.allocation_id,item) > safe(live.available_qty)) throw new Error(`${sourceText(source)} has insufficient available stock for all draft items.`);
    }
    if (total > MAX) throw new Error('The selected physical quantity exceeds the supported range.');
    return total;
  }
  $('addStockToResponse').onclick = () => {
    try {
      if (!active?.draft || active.loading) return;
      const amount = validateItem(active.draft);
      if (Object.values(active.inputs).some(value => String(value).trim())) throw new Error('Use + for the entered batch quantity, or clear that unadded quantity before continuing.');
      if (active.kind === 'original') {
        const o = byId(active.rid);
        if (amount + replacementCoverage(o.id) > o.eligible) throw new Error('Original stock plus proposed replacement coverage exceeds the eligible request quantity.');
        if(amount!==num(satisfyValue(o),'Quantity to Satisfy'))throw new Error('Original selected batch quantities must equal Quantity to Satisfy. Adjust the quantity or the selected batches.');
        direct.set(o.id,active.draft); activateEditor(null);
      } else {
        const group = findGroup(active.groupUid);
        if (!group) throw new Error('The original replacement proposal is no longer available.');
        const duplicate = group.items.find(item => item.item_id === active.draft.item_id && item !== active.savedItem);
        if (duplicate) throw new Error('This replacement item is already in this proposal. Use its Edit action instead.');
        if (active.savedItem) {
          const index = group.items.indexOf(active.savedItem);
          if (index < 0) throw new Error('This draft row was removed. Add it again instead of overwriting another item.');
          group.items[index] = active.draft;
        } else group.items.push(active.draft);
        if(group.originals.length===1) suggestions=suggestions.filter(s=>!(s.request_line_id===group.originals[0].request_line_id && s.item_id===active.draft.item_id));
        markGroup(group, individual(group) ? 'In Progress' : 'Completed');
        activateEditor({kind:'replacement',groupUid:group.uid,draft:null,savedItem:null,dirty:false,inputs:{},loading:false});
      }
      renderPicker(); renderDraft(); refreshOriginals(); updateSummary(); updateSequence(); fail('');
    } catch (error) { fail(error.message); }
  };
  const picker = $('groupItemPicker');
  function openItemSearch() {
    if (!active || active.kind !== 'replacement' || !canSwitch()) return;
    appliedItem = ''; searchPage = 1; searchSerial++; $('groupItemResults').replaceChildren(); $('groupItemQuery').value = '';
    $('groupPickerStatus').textContent = 'Press Enter to search';
    $('groupItemPrev').disabled = true; $('groupItemNext').disabled = true; window.ApexPagination.enhance($('groupItemPrev').parentElement,{page:1,pages:1,label:false,disabled:true}); if (!picker.open) picker.showModal(); $('groupItemQuery').focus();
  }
  $('chooseStockItem').onclick = openItemSearch;
  $('closeGroupPicker').onclick = () => { searchSerial++; picker.close(); };
  let appliedItem = '';
  async function searchItems(page, query = appliedItem) {
    const owner = active, group = findGroup(owner?.groupUid);
    if (!query || !group) return;
    const serial = ++searchSerial; $('groupPickerStatus').textContent = 'Searching…';
    try {
      const url = new URL(cfg.itemUrl,location.origin); url.searchParams.set('q',query); url.searchParams.set('page',page); url.searchParams.set('request_line_id',group.originals[0].request_line_id);
      const data = await api(url); if (serial !== searchSerial || active !== owner || !picker.open || findGroup(owner.groupUid) !== group) return;
      $('groupPickerStatus').textContent = `${data.start || 0}–${data.end || 0} of ${data.total || 0} eligible items`;
      $('groupItemPrev').disabled = !data.has_prev; $('groupItemNext').disabled = !data.has_next; $('groupItemResults').replaceChildren();
      appliedItem=query;searchPage=Number(data.page||1);window.ApexPagination.enhance($('groupItemPrev').parentElement,{page:searchPage,pages:data.pages||Math.max(1,Math.ceil(Number(data.total||0)/Number(data.per_page||10))),total:data.total,recordLabel:'eligible items',onPageChange:target=>searchItems(target)});
      (data.results || []).forEach(item => {
        const iid = String(item.item_id ?? item.id), originalOnly = group.originals.some(row=>iid === byId(row.request_line_id).item_id);
        const duplicate = group.items.some(row => row.item_id === iid);
        const button = document.createElement('button'); button.type = 'button'; button.className = 'group-picker-result'; button.disabled = originalOnly || duplicate;
        button.innerHTML = `<span><strong>${esc(item.item_name)}</strong><small>${esc(item.item_code)} · ${esc(item.nupco_code || '')}</small></span><span>${originalOnly ? 'Use Supply Original Item' : duplicate ? 'Already added · use Edit' : `${fmt(item.available_qty)} available`}</span>`;
        button.onclick = () => {
          if (active !== owner || duplicate || originalOnly || !picker.open) return;
          activateEditor({kind:'replacement',groupUid:group.uid,draft:itemFrom(item),savedItem:null,dirty:true,inputs:{},loading:false});
          renderPicker(); loadStock(); fail('');
        };
        $('groupItemResults').append(button);
      });
    } catch (error) { if (serial === searchSerial) $('groupPickerStatus').textContent = error.message; }
  }
  $('groupItemSearch').onsubmit = event => event.preventDefault();
  ApexEnter.bind($('groupItemQuery'), () => searchItems(1, $('groupItemQuery').value.trim()));
  $('groupItemPrev').onclick = () => { if (searchPage > 1) searchItems(searchPage - 1); };
  $('groupItemNext').onclick = () => searchItems(searchPage + 1);

  function makeDraftTable(rows) {
    const wrap = document.createElement('div'); wrap.className = 'table-wrap';
    wrap.innerHTML = '<table class="erp-table compact-table stock-draft-table" data-layout-key="delivery_requests.replacement_draft_items" data-layout-defaults="source" data-layout-module="Delivery Requests" data-layout-label="Warehouse Response · Replacement Draft Items" data-layout-permissions="warehouse_delivery_requests" data-layout-workspaces="life" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;delivery_requests/group_offer_replacement_allowed.html&quot;,&quot;blueprint&quot;:&quot;delivery_requests&quot;,&quot;endpoint&quot;:&quot;delivery_requests.edit_stock_response&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#savedGroups&quot;,&quot;row_template&quot;:&quot;delivery_requests.replacement_draft_items&quot;}" data-layout-access-rules="[[&quot;warehouse_delivery_requests&quot;,&quot;edit&quot;]]"><thead><tr><th data-layout-column="stock_item" data-layout-label="Stock Item" data-layout-required="true" data-layout-fixed="true">Stock Item</th><th data-layout-column="related_original_group" data-layout-label="Related Original / Group" data-layout-required="true" data-layout-fixed="true">Related Original / Group</th><th data-layout-column="total_selected_qty" data-layout-label="Total Selected Quantity" data-layout-required="true" data-layout-fixed="true">Total Selected Quantity</th><th data-layout-column="batches_locations" data-layout-label="Batches / Locations" data-layout-required="true" data-layout-fixed="true">Batches / Locations</th><th data-layout-column="action" data-layout-label="Action" data-layout-required="true" data-layout-fixed="true">Action</th></tr></thead><tbody></tbody></table>';
    const body = wrap.querySelector('tbody');
    rows.forEach(entry => {
      const {item} = entry, row = document.createElement('tr');
      const batches = new Set(item.allocations.map(a => String(a.inventory_id || a.batch || a.allocation_id))).size;
      /* apex-table-row: delivery_requests.replacement_draft_items */ row.innerHTML = `<td><strong>${esc(item.item.item_name)}</strong><small>${esc(item.item.item_code)} · ${esc(item.item.nupco_code || '')}</small></td><td>${esc(entry.label)}</td><td class="stock-amount">${fmt(qty(item))}</td><td><details><summary>${batches} batch${batches === 1 ? '' : 'es'} · ${item.allocations.length} location${item.allocations.length === 1 ? '' : 's'}</summary>${item.allocations.map(a => `<small>${esc(sourceText(a))} · MFG ${esc(a.mfg_date||a.manufacture_date||'—')} · EXP ${esc(a.expiry||a.exp_date||'—')} · Quantity ${fmt(a.quantity)}</small>`).join('')}</details></td><td class="stock-draft-action-cell"><div class="stock-draft-actions"><button type="button" class="btn btn-ghost btn-small" data-edit-draft>Edit</button><button type="button" class="btn btn-ghost stock-delete" data-delete-draft aria-label="Delete ${esc(item.item.item_name)} from response">${trash}</button></div></td>`;
      row.querySelector('[data-edit-draft]').onclick = entry.edit;
      row.querySelector('[data-delete-draft]').onclick = () => {
        if (!canSwitch()) return;
        entry.remove(); if (active?.savedItem === item) activateEditor(null);
        renderDraft(); refreshOriginals(); updateSummary(); if (stage === 2) renderPicker(); updateSequence(); fail('');
      };
      body.append(row);
    });
    return wrap;
  }
  function renderDraft() {
    const host = $('savedGroups'); host.replaceChildren();
    if (direct.size) host.append(makeDraftTable([...direct].map(([rid,item]) => ({item,label:`Original stock · ${originalLabel(rid)}`,edit:() => openOriginal(rid),remove:() => direct.delete(rid)}))));
    groups.forEach((group,index) => {
      const heading = document.createElement('div'); heading.className = 'stock-group-heading';
      heading.dataset.originalIds = group.originals.map(o => o.request_line_id).join(',');
      heading.dataset.groupMode = group.mode;
      heading.innerHTML = `<span><strong>${group.originals.length === 1 ? 'Item replacement' : 'Group replacement'} ${index + 1}</strong> · ${group.originals.map(o => `${esc(originalLabel(o.request_line_id))}: ${fmt(o.qty_to_satisfy)}`).join(' / ')}</span><button type="button" class="btn btn-ghost btn-small" data-edit-group>Edit Original Quantities</button><button type="button" class="btn btn-ghost btn-small" data-remove-group>Remove Group</button>`;
      heading.querySelector('[data-edit-group]').onclick = () => { if (canSwitch()) chooseMethod(group.originals.length === 1 ? 'item' : 'group',group); };
      heading.querySelector('[data-remove-group]').onclick = () => {
        if (!canSwitch()) return;
        groups = groups.filter(g => g !== group); markGroup(group, 'Pending'); if (active?.groupUid === group.uid) activateEditor(null);
        if (selectionGroup === group.uid) { method = null; selectionGroup = null; }
        renderDraft(); refreshOriginals(); updateSummary(); if (stage === 2) renderPicker(); fail('');
      };
      host.append(heading);
      if (group.items.length) host.append(makeDraftTable(group.items.map(item => ({item,label:`Alternative Stock Selected · basket ${index + 1}`,edit:() => openReplacement(group,item),remove:() => { group.items = group.items.filter(i => i !== item); markGroup(group, 'In Progress'); }}))));
      else { const p = document.createElement('p'); p.className = 'stock-empty'; p.textContent = 'No replacement item added yet.'; host.append(p); }
      const add = document.createElement('button'); add.type = 'button'; add.className = 'btn btn-ghost btn-small'; add.textContent = group.items.length ? '+ Add Another Replacement Item' : '+ Add Replacement Item'; add.dataset.addReplacementFor = group.originals.map(o => o.request_line_id).join(','); add.onclick = () => openReplacement(group, null, true); host.append(add);
    });
    renderSuggestions(host);
    if (!direct.size && !groups.length && !suggestions.length) host.innerHTML = '<p class="stock-empty">No stock items added. Select requested items in Step 1, then choose stock in Step 2.</p>';
  }
  function validateAll() {
    if (sent) throw new Error('This reply has already been sent. Open the saved request summary.');
    if (pendingEdit()) throw new Error('Add the current item to the response, or discard its changes, before reviewing.');
    if (method && !originals.every(o=>o.el.querySelector('[data-unable]').checked) && originals.some(o=>o.el.querySelector('[data-original-check]').checked)) {
      const selected=originals.filter(o=>o.el.querySelector('[data-original-check]').checked), previous=findGroup(selectionGroup);
      const unchanged=previous && selected.length===previous.originals.length && previous.originals.every(r=>selected.some(o=>o.id===r.request_line_id && safe(o.el.querySelector('[data-satisfy]').value)===safe(r.qty_to_satisfy)));
      const directReady=selected.every(o=>direct.has(o.id)&&supplyChoice(o)==='original');
      if(!unchanged&&!directReady)throw new Error('Continue to Select Stock to keep the selected replacement quantities, or clear this item selection.');
      method=null;selectionGroup=null;clearSelection();
    }
    if ((groups.length || suggestions.length) && !replacementsAllowed) throw new Error('Replacement is not permitted for this request.');
    if (groups.length > 100) throw new Error('A response supports up to 100 replacement groups.');
    const grouped = new Set();
    groups.forEach(group => {
      if (!group.originals.length || !group.items.length) throw new Error('Every replacement group needs original coverage and at least one added stock item.');
      if(cfg.requestType==='PRIVATE'){
        if(group.originals.some(row=>direct.has(row.request_line_id)))throw new Error('Private / Cash original and replacement stock cannot be combined on one line. Clear this item selection and choose one supply method.');
        if(group.originals.length!==1)throw new Error('Private / Cash replacements must be prepared item by item.');
        const physical=group.items.reduce((sum,item)=>sum+qty(item),0n);
        if(physical!==safe(group.originals[0].qty_to_satisfy))throw new Error('Private / Cash replacement stock quantity must equal Quantity to Satisfy.');
      }
      const itemIds = new Set();
      group.items.forEach(item => { if (itemIds.has(item.item_id)) throw new Error('Combine duplicate replacement items.'); itemIds.add(item.item_id); validateItem(item); });
      group.originals.forEach(row => {
        if (!byId(row.request_line_id) || grouped.has(row.request_line_id)) throw new Error('An original line is duplicated across replacement groups.');
        grouped.add(row.request_line_id); num(row.qty_to_satisfy,'Quantity to Satisfy');
      });
    });
    if(suggestions.length>200)throw new Error('Maximum 200 suggested alternatives per response.');
    suggestions.forEach(s=>{num(s.quantity,'Suggested quantity');if(!byId(s.request_line_id)||s.item_id===byId(s.request_line_id).item_id)throw new Error('Invalid suggested original or alternative.');});
    direct.forEach(validateItem);
    originals.forEach(o => {
      const original = qty(direct.get(o.id)), substitution = replacementCoverage(o.id), covered = original + substitution;
      if (covered > o.eligible) throw new Error(`${o.item.item_name}: the proposed coverage exceeds the eligible requirement.`);
      const unable = o.el.querySelector('[data-unable]').checked, reason = o.el.querySelector('[data-unable-reason]').value.trim();
      if (!covered && !suggestions.some(s=>s.request_line_id===o.id) && (!unable || !reason)) throw new Error(`${o.item.item_name}: add stock or give an Unable to Supply reason.`);
      if (suggestions.some(s=>s.request_line_id===o.id) && covered >= o.requested) throw new Error(`${o.item.item_name}: remove suggestions; its requirement is already covered.`);
      if (covered && unable) throw new Error(`${o.item.item_name}: remove the Unable to Supply decision or its stock selections.`);
      if (reason.length > 2000) throw new Error('Unable to Supply reasons must not exceed 2,000 characters.');
    });
  }
  function reviewItemLines(items) {
    return items.map(row => `<div class="stock-review-line"><strong>${esc(row.item.item.item_name)}</strong><small>${esc(row.item.item.item_code)} · ${esc(row.kind)}</small><div class="response-batches"><div class="response-batch-labels"><span>Batch / Location</span><span>MFG</span><span>EXP</span><span>Selected Quantity</span></div>${row.item.allocations.map(a=>`<div class="response-batch"><span><strong>${esc(a.batch||'Batch')}</strong><small>${esc(a.location||a.location_name||'')}</small></span><span>${esc(a.mfg_date||'—')}</span><span>${esc(a.expiry||a.exp_date||'—')}</span><strong>${fmt(a.quantity)}</strong></div>`).join('')}</div></div>`).join('');
  }
  function renderReview() {
    const bundles = [], grouped = new Set(groups.flatMap(g => g.originals.map(o => o.request_line_id)));
    originals.filter(o => !grouped.has(o.id)).forEach(o => {
      const item = direct.get(o.id), unable = o.el.querySelector('[data-unable]').checked;
      bundles.push({originals:[{o,exact:qty(item),substitute:0n}],items:item ? [{item,kind:'Original Stock'}] : [],status:unable ? 'Unable to Supply' : qty(item) === 0n ? 'No Original Stock Selected' : qty(item) === o.requested ? 'Original Stock' : 'Partial Original Stock',remark:unable ? o.el.querySelector('[data-unable-reason]').value.trim() : ''});
    });
    groups.forEach(group => {
      const items = group.originals.filter(o => direct.has(o.request_line_id)).map(o => ({item:direct.get(o.request_line_id),kind:'Original Stock'}));
      items.push(...group.items.map(item => ({item,kind:'Replacement Proposed'})));
      bundles.push({originals:group.originals.map(row => ({o:byId(row.request_line_id),exact:qty(direct.get(row.request_line_id)),substitute:safe(row.qty_to_satisfy)})),items,status:group.originals.length > 1 ? 'Collective Proposal' : 'Replacement Proposed',remark:''});
    });
    const reviewRows=bundles.map(bundle=>{
      const rows=bundle.items.length?bundle.items:[null],span=rows.length;
      const requested=bundle.originals.map(row=>`<div class="response-requested-line stock-review-requested"><div class="stock-review-line"><strong>${esc(row.o.item.item_name)}</strong><small>${esc(originalLabel(row.o.id))}</small></div><strong class="quantity-cell">${fmt(row.o.requested)}</strong></div>`).join('');
      const status=`<span class="status-badge">${esc(bundle.status)}</span>${bundle.originals.map(row=>`<div class="stock-review-line"><small>${esc(row.o.item.item_code)} · Original covered ${fmt(row.exact)}${row.substitute?` · Replacement coverage proposed ${fmt(row.substitute)}`:''} · Uncovered ${fmt(row.o.requested-row.exact-row.substitute)}</small></div>`).join('')}${bundle.remark?`<p class="proposal-important-note">${esc(bundle.remark)}</p>`:''}`;
      return rows.map((entry,index)=>`<tr>${index===0?`<td colspan="2" rowspan="${span}">${requested}</td>`:''}<td>${entry?reviewItemLines([entry]):'No stock proposed'}</td><td class="quantity-cell"><div class="stock-review-line stock-amount">${entry?fmt(qty(entry.item)):'0'}${entry?`<small>${esc(entry.item.item.item_code)}</small>`:''}</div></td>${index===0?`<td rowspan="${span}">${status}</td>`:''}</tr>`).join('');
    }).join('');
    $('reviewTable').innerHTML=`<table class="erp-table compact-table stock-review-table" data-layout-key="delivery_requests.replacement_supply_review" data-layout-defaults="source" data-layout-module="Delivery Requests" data-layout-label="Warehouse Response · Replacement Supply Review" data-layout-permissions="warehouse_delivery_requests" data-layout-workspaces="life" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;delivery_requests/group_offer_replacement_allowed.html&quot;,&quot;blueprint&quot;:&quot;delivery_requests&quot;,&quot;endpoint&quot;:&quot;delivery_requests.edit_stock_response&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#reviewTable&quot;}" data-layout-access-rules="[[&quot;warehouse_delivery_requests&quot;,&quot;edit&quot;]]"><colgroup><col style="width:21%"><col style="width:9%"><col style="width:43%"><col style="width:9%"><col style="width:18%"></colgroup><thead><tr><th data-layout-column="requested_item" data-layout-label="Requested Item" data-layout-required="true" data-layout-fixed="true">Requested Item</th><th class="quantity-head" data-layout-column="requested_qty" data-layout-label="Requested Quantity" data-layout-required="true" data-layout-fixed="true">Requested Quantity</th><th data-layout-column="proposed_supply_selected_batches" data-layout-label="Proposed Supply / Selected Batches" data-layout-required="true" data-layout-fixed="true">Proposed Supply / Selected Batches</th><th class="quantity-head" data-layout-column="proposed_qty" data-layout-label="Proposed Quantity" data-layout-required="true" data-layout-fixed="true">Proposed Quantity</th><th data-layout-column="coverage_status" data-layout-label="Coverage / Status" data-layout-required="true" data-layout-fixed="true">Coverage / Status</th></tr></thead><tbody>${reviewRows}</tbody></table>`;
    const tbody=$('reviewTable').querySelector('tbody');
    suggestions.forEach(s=>{const row=document.createElement('tr');row.innerHTML=`<td>${esc(byId(s.request_line_id).item.item_name)}<small>${esc(originalLabel(s.request_line_id))}</small></td><td>—<small>Requirement shown above</small></td><td>${esc(s.item.item_name)}<small>${esc(s.item.item_code)} · Suggested alternative</small></td><td>${fmt(s.quantity)}<small>Suggested quantity, not allocated</small></td><td><span class="status-badge">Alternative Proposed — No Stock Allocated</span><small>No batches / hold / booking; original uncovered quantity is unchanged.</small>${s.remarks?`<p>${esc(s.remarks)}</p>`:''}</td>`;tbody.append(row);});
    const totalsByItem = items => {
      const totals = new Map(); items.forEach(item => { const old = totals.get(item.item_id); totals.set(item.item_id,{code:item.item.item_code,quantity:qty(item) + (old?.quantity || 0n)}); });
      return [...totals.values()].map(row => `${esc(row.code)}: <strong>${fmt(row.quantity)}</strong>`).join(' · ') || '—';
    };
    const uncovered = originals.filter(o => o.requested > qty(direct.get(o.id)) + replacementCoverage(o.id));
    const unable = originals.filter(o => o.el.querySelector('[data-unable]').checked);
    $('reviewTotals').innerHTML = `<span>Original items requested: <strong>${originals.length}</strong></span><span>Original stock covered: ${totalsByItem([...direct.values()])}</span><span>Replacement items proposed: <strong>${groups.reduce((n,g) => n + g.items.length,0)}</strong></span><span>Replacement quantities: ${totalsByItem(groups.flatMap(g => g.items))}</span><span>Uncovered: ${uncovered.map(o => `${esc(originalLabel(o.id))}: <strong>${fmt(o.requested - qty(direct.get(o.id)) - replacementCoverage(o.id))}</strong>`).join(' · ') || 'None'}</span><span>Unable to Supply: <strong>${unable.length}</strong></span>`;
    $('reviewWarnings').hidden = !groups.length && !suggestions.length;
    $('reviewWarnings').textContent = 'Replacement coverage is proposed against the original requirement. Different products are not treated as one-to-one units. Suggestion-only lines have no allocated stock or confirmed coverage; Warehouse must select and validate stock before Booking.';
  }
  function reviewResponse() {
    if(!enforcePlanChoice())return;
    try { validateAll(); groups.forEach(g => markGroup(g, 'Completed')); renderReview(); setStage(3); fail(''); }
    catch (error) { fail(error.message); }
  }
  $('reviewResponse').onclick = reviewResponse;
  function payload() {
    const cleanItem = item => ({item_id:item.item_id,quantity:String(qty(item)),allocations:item.allocations.map(row => ({allocation_id:row.allocation_id,quantity:String(num(row.quantity))}))});
    if(cfg.requestType==='PRIVATE'){
      if(suggestions.length)throw new Error('Private / Cash response requires actual selected stock and batches.');
      return {version:cfg.editor.version,warehouse_reply_remarks:$('groupWarehouseRemarks').value,lines:originals.map(o=>{
        if(o.el.querySelector('[data-unable]').checked)return {request_line_id:o.id,disposition:'UNABLE_TO_SUPPLY',unable_remark:o.el.querySelector('[data-unable-reason]').value.trim()};
        const group=groupForLine(o.id),items=direct.has(o.id)?[direct.get(o.id)]:(group?.items||[]);
        return {request_line_id:o.id,disposition:'STOCK_PROPOSED',original_qty_consumed:String(items.reduce((n,item)=>n+qty(item),0n)),fulfillments:items.map(item=>({item_id:item.item_id,physical_qty:String(qty(item)),allocations:cleanItem(item).allocations}))};
      })};
    }
    return {workflow:'STOCK_RESPONSE_V2',version:cfg.editor.version,
      original_stock:[...direct].map(([rid,item]) => ({request_line_id:rid,...cleanItem(item)})),
      groups:groups.map(group => ({mapping_mode:'COLLECTIVE',originals:clone(group.originals),items:group.items.map(cleanItem)})),
      unable:originals.filter(o => o.el.querySelector('[data-unable]').checked).map(o => ({request_line_id:o.id,unable_remark:o.el.querySelector('[data-unable-reason]').value.trim()})),
      suggestions:suggestions.map(s=>({request_line_id:s.request_line_id,item_id:s.item_id,quantity:s.quantity,remarks:s.remarks})),
      warehouse_reply_remarks:$('groupWarehouseRemarks').value};
  }
  $('downloadDraftSummary').onclick = async () => {
    if (busy || sent || stage !== 3) return;
    try {
      validateAll(); fail('');
      $('downloadDraftSummary').disabled = true;
      const response = await fetch(cfg.draftPdfUrl, {
        method:'POST',credentials:'same-origin',
        headers:{Accept:'application/pdf','Content-Type':'application/json','X-CSRFToken':csrf},
        body:JSON.stringify(payload()),
      });
      if (!response.ok || !(response.headers.get('content-type') || '').includes('application/pdf')) {
        const explanation = await response.text();
        throw new Error(`Unable to generate the draft PDF (${response.status}). Check the stock selections and retry.`);
      }
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob), link = document.createElement('a');
      link.href = objectUrl;link.download = `Delivery_Request_${cfg.requestId}_DRAFT_Summary.pdf`;
      document.body.append(link);link.click();link.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 2000);
    } catch(error) { fail(error.message); }
    finally { $('downloadDraftSummary').disabled = false; }
  };
  $('submitGroupOffer').onclick = async () => {
    if (busy || sent || stage !== 3) return;
    let controls = [], disabled = [];
    try {
      validateAll(); const data = approvalControl.attach(payload()); busy = true; fail('');
      controls = [...$('groupOffer').querySelectorAll('button,input,textarea')]; disabled = controls.map(control => control.disabled); controls.forEach(control => control.disabled = true);
      const response = await api(cfg.sendUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
      sent = true; try {window.ApexWorkspaceStorage.session.removeItem(draftKey);window.ApexWorkspaceStorage.session.removeItem(legacyDraftKey);}catch(_){}
      if (response.warnings?.length) {
        $('offerSummary').textContent = `${response.message || 'Response saved.'} ${response.warnings.join(' ')}`;
        const link = document.createElement('a'); link.className = 'btn btn-primary'; link.href = cfg.detailsUrl; link.textContent = 'Open Saved Request'; $('submitGroupOffer').after(link);
      } else location.assign(cfg.detailsUrl);
    } catch (error) { fail(error.message); }
    finally { controls.forEach((control,index) => control.disabled = sent ? true : disabled[index]); busy = false; }
  };

  function suggestionError(message='') {$('suggestionError').textContent=message;$('suggestionError').hidden=!message;}
  function openSuggestion(rid, existing=null) {
    const o=byId(rid); if(!replacementsAllowed || !o)return fail('Replacement is not authorized for this request.');
    if(active?.kind==='original' && active.rid===rid && active.draft && active.dirty){
      try{
        if(active.loading)throw new Error('Wait for stock validation to finish.');
        if(Object.values(active.inputs||{}).some(value=>String(value).trim()))throw new Error('Use + for the entered batch quantity before proposing an alternative.');
        if(qty(active.draft)>0n){
          const amount=validateItem(active.draft);
          if(amount+replacementCoverage(rid)>o.eligible)throw new Error('Original stock exceeds the eligible request quantity.');
          direct.set(rid,active.draft);activateEditor(null);renderPicker();renderDraft();refreshOriginals();updateSummary();saveDraft();
        }
      }catch(error){return fail(error.message);}
    }

    if(o.eligible-qty(direct.get(rid))-replacementCoverage(rid)<=0n)return fail('No uncovered requirement remains.');
    suggestionSerial++;suggestionPage=1;appliedSuggestion='';
    const draft=suggestionDrafts.get(`${rid}:${existing?.item_id||'new'}`);
    suggestionEdit={rid,existing,item:draft?.item || (existing?{item_id:existing.item_id,item:clone(existing.item)}:null)};
    $('suggestionOriginal').innerHTML=`<strong>${esc(o.item.item_name)}</strong>${poIdentity(o.id)}<small>${esc(o.item.item_code)} · NUPCO ${esc(o.item.nupco_code || '—')}</small><span>Requested ${fmt(o.requested)} · Original stock selected ${fmt(qty(direct.get(rid)))} · Remaining uncovered ${fmt(o.eligible-qty(direct.get(rid))-replacementCoverage(rid))}</span>`;
    $('suggestionSelected').textContent=suggestionEdit.item?.item.item_name||'Choose an item';
    $('suggestionQty').value=draft?.quantity??existing?.quantity??'';$('suggestionRemarks').value=draft?.remarks??existing?.remarks??'';
    $('suggestionQuery').value=draft?.query||'';$('suggestionResults').replaceChildren();$('suggestionPrev').disabled=true;$('suggestionNext').disabled=true;window.ApexPagination.enhance($('suggestionPrev').parentElement,{page:1,pages:1,label:false,disabled:true});
    $('addSuggestion').textContent=existing?'Update Response Item':'Add to Response';$('addSuggestion').hidden=cfg.requestType==='PRIVATE';updateAlternativeAvailability();suggestionError();
    $('suggestionPicker').showModal();$('suggestionQuery').focus();
  }
  let appliedSuggestion = '';
  async function searchSuggestions(page,query=appliedSuggestion) {
    if(!suggestionEdit)return;const owner=suggestionEdit;
    if(query.length<2)return suggestionError('Enter at least two characters and press Enter to search.');
    const serial=++suggestionSerial;const url=new URL(cfg.itemUrl,location.origin);
    url.searchParams.set('suggestion','1');url.searchParams.set('request_line_id',owner.rid);url.searchParams.set('q',query);url.searchParams.set('page',page);
    try { const data=await api(url); if(serial!==suggestionSerial||owner!==suggestionEdit||!$('suggestionPicker').open)return;
      suggestionError();$('suggestionResults').replaceChildren();$('suggestionPrev').disabled=!data.has_prev;$('suggestionNext').disabled=!data.has_next;
      appliedSuggestion=query;suggestionPage=Number(data.page||1);window.ApexPagination.enhance($('suggestionPrev').parentElement,{page:suggestionPage,pages:data.pages,total:data.total,recordLabel:'eligible items',onPageChange:target=>searchSuggestions(target)});
      (data.results||[]).forEach(item=>{const iid=String(item.item_id||item.id),duplicate=suggestions.some(s=>s!==owner.existing&&s.request_line_id===owner.rid&&s.item_id===iid);
        const button=document.createElement('button');button.type='button';button.className='group-picker-result';button.disabled=duplicate||iid===byId(owner.rid).item_id;
        button.innerHTML=`<span><strong>${esc(item.item_name)}</strong><small>${esc(item.item_code)} · ${esc(item.nupco_code||'')}</small></span><small>${duplicate?'Already suggested · use Edit':item.available_qty===undefined?'Availability rechecked on stock selection':`${fmt(item.available_qty)} eligible available`}</small>`;
        button.onclick=()=>{if(owner!==suggestionEdit)return;owner.item={item_id:iid,available_qty:item.available_qty===undefined?null:String(item.available_qty),item:{item_name:item.item_name,item_code:item.item_code,nupco_code:item.nupco_code||''}};$('suggestionSelected').textContent=item.item_name;updateAlternativeAvailability();$('suggestionQty').focus();saveSuggestionDraft();};$('suggestionResults').append(button);
      });if(!(data.results||[]).length)suggestionError('No matching active Items found.');
    }catch(error){if(serial===suggestionSerial&&owner===suggestionEdit)suggestionError(error.message);}
  }
  function updateAlternativeAvailability() {
    const item=suggestionEdit?.item,known=item?.available_qty!==null && item?.available_qty!==undefined;
    $('alternativeAvailability').textContent=!item?'':known?`${fmt(item.available_qty)} eligible available · selecting an item does not reserve stock`:'Availability will be rechecked in the stock selector';
    $('selectAlternativeStock').disabled=!item || (known && safe(item.available_qty)===0n);
  }
  $('selectAlternativeStock').onclick=()=>{
    try {
      const edit=suggestionEdit,o=edit&&byId(edit.rid);
      if(!replacementsAllowed||!o||!edit.item)throw new Error('Choose an authorized alternative item first.');
      if(pendingEdit())throw new Error('Add the current original batch selection to Response first, or discard its changes. Your alternative choices are retained.');
      const group=groupForLine(o.id);
      if(group && !individual(group))throw new Error('This original belongs to a group proposal. Use its Edit Group Replacement action.');
      if(group?.items.some(item=>item.item_id===edit.item.item_id))throw new Error('This alternative stock item is already added. Use its Edit action.');
      if(o.eligible-qty(direct.get(o.id))-replacementCoverage(o.id,group?.uid)<=0n)throw new Error('No uncovered eligible requirement remains.');
      saveSuggestionDraft();$('suggestionPicker').close();suggestionSerial++;
      o.el.querySelector('[data-unable]').checked=false;
      if(group) {
        activateEditor(null);openReplacement(group);
        activateEditor({kind:'replacement',groupUid:group.uid,draft:itemFrom(edit.item),savedItem:null,dirty:true,inputs:{},loading:false});
        renderPicker();loadStock();
      } else {
        chooseMethod('item',null,false);
        o.el.querySelector('[data-original-check]').checked=true;
        o.el.querySelector('[data-supply-method][value="replacement"]').checked=true;
        // Do not invent equivalence from the alternative's proposed quantity.
        pendingAlternative={rid:o.id,item:clone(edit.item)};
        refreshOriginals();o.el.querySelector('[data-satisfy]').focus();
      }
      saveDraft();
    }catch(error){suggestionError(error.message);}
  };
  $('suggestionSearch').onsubmit=e=>e.preventDefault();
  ApexEnter.bind($('suggestionQuery'),()=>searchSuggestions(1,$('suggestionQuery').value.trim()));
  $('suggestionPrev').onclick=()=>{if(suggestionPage>1)searchSuggestions(suggestionPage-1);};
  $('suggestionNext').onclick=()=>searchSuggestions(suggestionPage+1);
  function saveSuggestionDraft(){if(!suggestionEdit)return;const e=suggestionEdit;suggestionDrafts.set(`${e.rid}:${e.existing?.item_id||'new'}`,{item:e.item,quantity:$('suggestionQty').value,remarks:$('suggestionRemarks').value,query:$('suggestionQuery').value});saveDraft();}
  $('backSuggestion').onclick=()=>{saveSuggestionDraft();$('suggestionPicker').close();suggestionSerial++;};
  $('suggestionPicker').addEventListener('cancel',saveSuggestionDraft);
  $('suggestionPicker').addEventListener('input',saveSuggestionDraft);
  $('suggestionPicker').addEventListener('change',saveSuggestionDraft);
  $('suggestionPicker').addEventListener('close',()=>{suggestionSerial++;});
  $('addSuggestion').onclick=()=>{
    try {const edit=suggestionEdit;if(!edit?.item)throw new Error('Choose a suggested Item.');
      const amount=num($('suggestionQty').value,'Suggested quantity'), remarks=$('suggestionRemarks').value.trim();
      if(remarks.length>2000)throw new Error('Remarks must be at most 2,000 characters.');
      if(suggestions.some(s=>s!==edit.existing&&s.request_line_id===edit.rid&&s.item_id===edit.item.item_id))throw new Error('This alternative is already suggested. Use Edit.');
      const proposal={request_line_id:edit.rid,...edit.item,quantity:String(amount),remarks};
      if(edit.existing){const index=suggestions.indexOf(edit.existing);if(index<0)throw new Error('This suggestion was removed.');suggestions[index]=proposal;}else suggestions.push(proposal);
      // A zero-stock original editor can be left empty, but never discard entered batches.
      if(active?.kind==='original'&&active.rid===edit.rid&&!active.dirty&&!qty(active.draft))activateEditor(null);
      suggestionDrafts.delete(`${edit.rid}:${edit.existing?.item_id||'new'}`);$('suggestionPicker').close();suggestionEdit=null;renderDraft();refreshOriginals();updateSummary();if(stage===2)renderPicker();saveDraft();
    }catch(error){suggestionError(error.message);}
  };
  function renderSuggestions(host) {
    const rids=[...new Set(suggestions.map(s=>s.request_line_id))];
    rids.forEach(rid=>{
      const wrap=document.createElement('div');wrap.className='table-wrap';wrap.innerHTML=`<h4>Suggested Alternatives · ${esc(originalLabel(rid))}</h4><table class="erp-table compact-table stock-draft-table" data-layout-key="delivery_requests.replacement_suggested_items" data-layout-defaults="source" data-layout-module="Delivery Requests" data-layout-label="Warehouse Response · Replacement Suggested Items" data-layout-permissions="warehouse_delivery_requests" data-layout-workspaces="life" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;delivery_requests/group_offer_replacement_allowed.html&quot;,&quot;blueprint&quot;:&quot;delivery_requests&quot;,&quot;endpoint&quot;:&quot;delivery_requests.edit_stock_response&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#savedGroups&quot;,&quot;row_template&quot;:&quot;delivery_requests.replacement_suggested_items&quot;}" data-layout-access-rules="[[&quot;warehouse_delivery_requests&quot;,&quot;edit&quot;]]"><thead><tr><th data-layout-column="suggested_item" data-layout-label="Suggested Item" data-layout-required="true" data-layout-fixed="true">Suggested Item</th><th data-layout-column="suggested_qty" data-layout-label="Suggested Quantity" data-layout-required="true" data-layout-fixed="true">Suggested Quantity</th><th data-layout-column="status_remarks" data-layout-label="Status / Remarks" data-layout-required="true" data-layout-fixed="true">Status / Remarks</th><th data-layout-column="action" data-layout-label="Action" data-layout-required="true" data-layout-fixed="true">Action</th></tr></thead><tbody></tbody></table>`;
      suggestions.filter(s=>s.request_line_id===rid).forEach(s=>{const row=document.createElement('tr');row.dataset.suggestedOriginal=rid;/* apex-table-row: delivery_requests.replacement_suggested_items */ row.innerHTML=`<td>${esc(s.item.item_name)}<small>${esc(s.item.item_code)}</small></td><td>${fmt(s.quantity)}</td><td><span class="status-badge">Alternative Proposed — Stock Not Allocated</span><small>${esc(s.remarks)}</small></td><td class="stock-draft-action-cell"><div class="stock-draft-actions"><button type="button" class="btn btn-ghost btn-small" data-edit-suggestion>Edit</button><button type="button" class="btn btn-ghost stock-delete" data-delete-suggestion aria-label="Delete suggested ${esc(s.item.item_name)}">${trash}</button></div></td>`;
        row.querySelector('[data-edit-suggestion]').onclick=()=>openSuggestion(rid,s);row.querySelector('[data-delete-suggestion]').onclick=()=>{suggestions=suggestions.filter(x=>x!==s);renderDraft();refreshOriginals();updateSummary();saveDraft();};wrap.querySelector('tbody').append(row);
      });host.append(wrap);
      const more=document.createElement('button');more.type='button';more.className='btn btn-ghost btn-small';more.textContent='+ Add Another Replacement Item';more.onclick=()=>openSuggestion(rid);host.append(more);
    });
  }
  // This is tab-local, user/request/version-scoped draft UI state, not an
  // authoritative business record. Every final submission is validated again.
  const draftKey=`apexWarehouseDraft:${cfg.workspace}:${cfg.actorId||'fixture'}:${cfg.requestId}:${cfg.editor.version||0}`;
  const legacyDraftKey=`apexWarehouseDraft:${cfg.actorId||'fixture'}:${cfg.requestId}:${cfg.editor.version||0}`;
  function saveDraft() {
    if(sent||draftControls?.isPending())return;
    if(!direct.size&&!groups.length&&!suggestions.length&&!active&&!originals.some(o=>o.el.querySelector('[data-original-check]').checked||o.el.querySelector('[data-unable]').checked||o.el.querySelector('[data-satisfy]')?.value.trim())&&!$('groupWarehouseRemarks').value.trim()){try{window.ApexWorkspaceStorage.session.removeItem(draftKey);window.ApexWorkspaceStorage.session.removeItem(legacyDraftKey);}catch(_){}return;}
    try {
      const current=active?{...active,savedItem:null,savedItemId:active.savedItem?.item_id||null,loading:false}:null;
      const form=originals.map(o=>({id:o.id,checked:o.el.querySelector('[data-original-check]').checked,satisfy:o.el.querySelector('[data-satisfy]').value,unable:o.el.querySelector('[data-unable]').checked,reason:o.el.querySelector('[data-unable-reason]').value,supply:o.el.querySelector('[data-supply-method]:checked')?.value||''}));
      const state={v:1,workspace:cfg.workspace,planMethod,pendingAlternative,time:Date.now(),direct:[...direct],groups,suggestions,suggestionDrafts:[...suggestionDrafts],counter,active:current,stage,method,selectionGroup,returnSelection,lineState:[...lineState],form,remarks:$('groupWarehouseRemarks').value};
      const encoded=JSON.stringify(state);if(encoded.length<1500000){window.ApexWorkspaceStorage.session.setItem(draftKey,encoded);window.ApexWorkspaceStorage.session.removeItem(legacyDraftKey);}
    }catch(_){/* Storage restrictions never replace canonical saved data. */}
  }
  function restoreDraft() {
    try {
      const raw=window.ApexWorkspaceStorage.session.getItem(draftKey)||window.ApexWorkspaceStorage.session.getItem(legacyDraftKey);if(!raw)return false;const state=JSON.parse(raw);
      if(![1,2].includes(state.v)||Date.now()-state.time>86400000||!Array.isArray(state.direct)||!Array.isArray(state.groups))return false;
      if((state.workspace&&state.workspace!==cfg.workspace)||state.form.some(r=>!byId(r.id))||state.groups.some(g=>g.originals.some(o=>!byId(o.request_line_id))))return false;
      direct.clear();state.direct.forEach(([rid,item])=>direct.set(rid,item));groups=state.groups;suggestions=state.suggestions||[];counter=state.counter||0;(state.suggestionDrafts||[]).forEach(([key,value])=>{if(byId(key.split(':')[0]))suggestionDrafts.set(key,value);});
      (state.lineState||[]).forEach(([rid,value])=>{if(lineState.has(rid))lineState.set(rid,value);});
      planMethod=['item','group'].includes(state.planMethod)?state.planMethod:(originals.length===1?'item':null);
      active=state.active;if(active){active.loading=false;active.savedItem=active.kind==='original'?direct.get(active.rid)||null:findGroup(active.groupUid)?.items.find(i=>i.item_id===active.savedItemId)||null;}
      pendingAlternative=state.pendingAlternative && byId(state.pendingAlternative.rid)?state.pendingAlternative:null;method=state.method;selectionGroup=state.selectionGroup;returnSelection=state.returnSelection||null;$('groupWarehouseRemarks').value=state.remarks||'';
      state.form.forEach(r=>{const o=byId(r.id);o.el.querySelector('[data-original-check]').checked=r.checked;o.el.querySelector('[data-satisfy]').value=r.satisfy;o.el.querySelector('[data-unable]').checked=r.unable;o.el.querySelector('[data-unable-reason]').value=r.reason;const choice=o.el.querySelector(`[data-supply-method][value="${r.supply||''}"]`);if(choice)choice.checked=true;});
      const next=[1,2,3].includes(state.stage)?state.stage:1; if(next===3)renderReview();setStage(next);
      if(active?.draft&&(!requiresPlanMethod||planMethod))loadStock();return true;
    }catch(_){return false;}
  }
  ['input','change','click'].forEach(event=>$('groupOffer').addEventListener(event,()=>{if(!sent)setTimeout(saveDraft,0);}));
  document.querySelector('.hero-strip a')?.addEventListener('click',saveDraft);
  window.addEventListener('beforeunload',saveDraft);
  // Server prefill retains earlier proposal choices, including quantity-only,
  // batch-only and Unable-to-Supply revisions. Do not reconstruct from labels.
  const saved = cfg.editor.stock_response;
  function restoreServerResponse() {
  if (saved) {
    suggestions=(saved.suggestions||[]).map(s=>({...s,request_line_id:String(s.request_line_id),item_id:String(s.item_id),quantity:String(s.quantity)}));
    (saved.original_stock || []).forEach(item => direct.set(String(item.request_line_id),itemFrom(item)));
    groups = (saved.groups || []).map(group => ({uid:group.originals.length === 1 ? `line:${String(group.originals[0].request_line_id)}` : `g${++counter}`,mode:group.originals.length === 1 ? 'item' : 'group',originals:group.originals.map(o => ({request_line_id:String(o.request_line_id),qty_to_satisfy:String(o.qty_to_satisfy)})),items:group.items.map(itemFrom)}));
    groups.forEach(group => {
      markGroup(group, 'Completed');
      group.originals.forEach(o => { lineState.get(o.request_line_id).satisfy = o.qty_to_satisfy; });
    });
    (saved.unable || []).forEach(row => { const original = byId(row.request_line_id); if (!original) return; original.el.querySelector('[data-unable]').checked = true; original.el.querySelector('[data-unable-reason]').value = row.unable_remark || ''; });
    if (saved.warnings?.length) fail(saved.warnings.join(' '));
  } else if (cfg.editor.lines?.length) {
    // Never open an empty revision form if an older cached payload lacks the
    // new normalized prefill. A fresh page is required; saved data is untouched.
    fail('The saved reply uses an older editor payload. Refresh this page before editing; the existing response has not been changed.');
    $('reviewResponse').disabled = true;
  }

    planMethod=groups.some(group=>group.originals.length>1)?'group':'item';
    originals.forEach(o=>{const group=groupForLine(o.id),item=direct.get(o.id),choice=group?'replacement':item?'original':'';if(choice){o.el.querySelector(`[data-supply-method][value="${choice}"]`).checked=true;o.el.querySelector('[data-original-check]').checked=true;o.el.querySelector('[data-satisfy]').value=group?String(group.originals.find(r=>r.request_line_id===o.id).qty_to_satisfy):String(qty(item));}});
    setStage(1);return true;
  }
  if(cfg.requestType==='PRIVATE')$('groupMethod').hidden=true;
  let storedDraft=null;
  try {
    const candidate=JSON.parse(window.ApexWorkspaceStorage.session.getItem(draftKey)||window.ApexWorkspaceStorage.session.getItem(legacyDraftKey)||'null');
    if(candidate&&(!candidate.workspace||candidate.workspace===cfg.workspace)&&[1,2].includes(candidate.v)&&Date.now()-candidate.time<86400000&&Array.isArray(candidate.direct)&&Array.isArray(candidate.groups)&&Array.isArray(candidate.form)&&candidate.form.every(r=>byId(r.id))&&candidate.groups.every(g=>g.originals.every(o=>byId(o.request_line_id))))storedDraft=candidate;
  }catch(_){}
  const hasServerDraft=Boolean(saved&&((saved.original_stock||[]).length||(saved.groups||[]).length||(saved.suggestions||[]).length||(saved.unable||[]).length));
  setStage(1);
  draftControls=window.ApexWarehouseDrafts?.mount({state:storedDraft||(hasServerDraft?saved:null),server:!storedDraft&&hasServerDraft,originals,workspace:cfg.workspaceLabel,
    onContinue:()=>{const restored=storedDraft?restoreDraft():restoreServerResponse();if(!restored)fail('This saved draft is no longer compatible with the current request. Discard it and select the current stock.');else saveDraft();return restored;},
    onDiscard:()=>{window.ApexWorkspaceStorage.session.removeItem(draftKey);window.ApexWorkspaceStorage.session.removeItem(legacyDraftKey);
      direct.clear();groups=[];suggestions=[];suggestionDrafts.clear();activateEditor(null);method=null;selectionGroup=null;returnSelection=null;pendingAlternative=null;
      originals.forEach(o=>{o.el.querySelector('[data-original-check]').checked=false;o.el.querySelector('[data-unable]').checked=false;o.el.querySelector('[data-unable-reason]').value='';const input=o.el.querySelector('[data-satisfy]');if(input)input.value='';o.el.querySelectorAll('[data-supply-method]').forEach(radio=>radio.checked=false);lineState.set(o.id,{satisfy:'',progress:'Pending'});});
      $('groupWarehouseRemarks').value='';if(typeof planMethod!=='undefined')planMethod=originals.length===1?'item':null;setStage(1);
    }
  });
  enforcePlanChoice();

  document.addEventListener('apex:warehouse-presentation-request',()=>{
    const group=active?.kind==='replacement'?findGroup(active.groupUid):null;
    const ids=active?.kind==='original'?[active.rid]:group?group.originals.map(o=>o.request_line_id):originals.map(o=>o.id);
    const selected=originals.filter(o=>ids.includes(o.id));
    let original=selected.reduce((n,o)=>n+qty(direct.get(o.id)),0n);
    if(active?.kind==='original') original=original-qty(active.savedItem)+qty(active.draft);
    const selectedGroups=groups.filter(g=>g.originals.some(o=>ids.includes(o.request_line_id)));
    let replacement=selectedGroups.flatMap(g=>g.items).reduce((n,item)=>n+qty(item),0n);
    if(active?.kind==='replacement')replacement=replacement-qty(active.savedItem)+qty(active.draft);
    const coverage=selectedGroups.filter(g=>g.items.length||(active?.groupUid===g.uid&&qty(active.draft)>0n)).flatMap(g=>g.originals).filter(o=>ids.includes(o.request_line_id)).reduce((n,o)=>n+safe(o.qty_to_satisfy),0n);
    const satisfy=group?group.originals.reduce((n,o)=>n+safe(o.qty_to_satisfy),0n):selected.reduce((n,o)=>n+(typeof planQty==='function'&&stage===2?planQty(o.id):o.requested),0n);
    const target=selected.reduce((n,o)=>n+o.requested,0n);
    const uncovered=target-original-coverage;
    document.dispatchEvent(new CustomEvent('apex:warehouse-presentation',{detail:{stage,ids,
      label:group?'Replacement group':selected.length===1?selected[0].item.item_name:'Whole request',
      satisfy:String(satisfy),original:String(original),replacement:String(replacement),coverage:String(coverage),target:String(target),uncovered:String(uncovered>0n?uncovered:0n),total:String(original+replacement),
      loading:Boolean(active?.loading),error:active?.loadError||'',dirty:Boolean(active?.dirty),
      progress:originals.map(o=>({id:o.id,text:o.el.querySelector('[data-original-progress]')?.textContent||'Pending'}))}}));
  });
  document.addEventListener('apex:warehouse-save-draft',()=>{
    saveDraft();let saved=false;try{const data=JSON.parse(window.ApexWorkspaceStorage.session.getItem(draftKey)||'null');saved=Boolean(data&&Date.now()-data.time<2000);}catch(_){}
    const status=$('awDraftStatus');if(status)status.textContent=saved?'Draft saved in this browser tab. No stock is committed until Send.':'Draft could not be saved in this browser tab. Keep this page open.';
  });
})();
