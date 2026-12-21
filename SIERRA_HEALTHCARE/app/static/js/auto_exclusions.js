/* 0187: one canonical Sales PO, deliberate whole/line scope; no stock writes. */
(() => {
  'use strict';
  const root = document.getElementById('aaExcludedWorkspace'); if (!root || root.dataset.exclusionsBound) return;
  root.dataset.exclusionsBound = '1';
  const $ = id => document.getElementById(id), esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const base = root.dataset.api, csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const mayEdit = root.dataset.canEdit === '1';
  let page = 1, candidatePage = 1, appliedSearch = '', candidateSearch = '', po = null, selected = new Set(), removePath = null;
  let listVersion = 0, searchVersion = 0, lineVersion = 0, saving = false;
  async function api(url, init = {}) {
    const response = await fetch(url, {credentials:'same-origin', cache:'no-store', ...init,
      headers:{Accept:'application/json','X-CSRFToken':csrf, ...(init.headers || {})}});
    const result = await response.json().catch(() => ({}));
    if (!response.ok || !result.ok) throw Error(result.message || `Request failed (${response.status})`);
    return result;
  }
  const post = (url, data = {}) => api(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)});
  function message(text, error = false) { $('excludedFeedback').textContent=text; $('excludedFeedback').hidden=!text; $('excludedFeedback').dataset.error=String(error); }
  function error(text) { $('excludedDialogError').textContent=text; $('excludedDialogError').hidden=!text; }
  function pager(node, pages, current, action) {
    node.replaceChildren(); if (pages <= 1) return;
    const count = innerWidth < 600 ? 4 : 10;
    const start = Math.max(1, Math.min(current - Math.floor(count / 2), pages - count + 1));
    const choices = [['First',1], ...Array.from({length:Math.min(pages,count)}, (_, i) => [String(start+i),start+i]), ['Last',pages]];
    for (const [label, number] of choices) {
      const button=document.createElement('button'); button.type='button';button.className='btn btn-secondary btn-small';
      button.textContent=label;button.disabled=number===current;
      if (label===String(current)) button.setAttribute('aria-current','page');
      button.addEventListener('click',()=>action(number));node.append(button);
    }
  }
  function ruleMarkup(rule, group) {
    const identity = group.scope === 'PO' ? 'All current and future applicable lines' : `Line ${rule.line_number} · ${rule.item_name}`;
    return `<div class="aa-exclusion-rule"><strong>${esc(identity)}</strong>${rule.nupco_code?`<div class="mono">${esc(rule.nupco_code)}</div>`:''}<div>${esc(rule.created_at)} · ${esc(rule.author)}</div><p class="aa-exclusion-reason">${esc(rule.reason || 'No reason provided')}</p>${mayEdit && group.scope==='LINE'?`<button type="button" class="btn btn-secondary btn-small" data-restore-id="${esc(rule.id)}" data-restore-label="${esc(`PO ${group.po_number} / Line ${rule.line_number}`)}">Restore Line</button>`:''}</div>`;
  }
  async function load() {
    const version=++listVersion; message(''); root.setAttribute('aria-busy','true');
    try {
      const data=await api(`${base}?q=${encodeURIComponent(appliedSearch)}&page=${page}`); if(version!==listVersion)return;
      page=data.page;$('excludedCount').textContent=`${data.total} POs with active exclusions`;
      $('excludedRows').innerHTML=data.rows.map(r=>`<tr><td class="mono">${esc(r.po_number)}</td><td>${esc(r.hospital)}</td><td>${esc(r.area)}</td><td>${esc(r.po_type)}</td><td>${esc(r.status)}</td><td><span class="status-badge">${esc(r.scope_label)}</span></td><td>${r.scope==='PO'?ruleMarkup(r.rules[0],r):`<details><summary>${r.rules.length} excluded line(s): ${esc(r.rules.map(x=>x.line_number).join(', '))}</summary>${r.rules.map(x=>ruleMarkup(x,r)).join('')}</details>`}</td><td>${mayEdit?(r.scope==='PO'?`<button type="button" class="btn btn-secondary btn-small" data-restore-id="${esc(r.rules[0].id)}" data-restore-label="${esc(`entire PO ${r.po_number}`)}">Remove Entire PO Exclusion</button>`:`<button type="button" class="btn btn-secondary btn-small" data-restore-po="${esc(r.po_id)}" data-restore-label="${esc(`all authorized line exclusions for PO ${r.po_number}`)}">Restore All Lines</button>`):'Read-only'}</td></tr>`).join('') || '<tr><td colspan="8">No active excluded Sales POs.</td></tr>';
      pager($('excludedPager'),data.pages,page,n=>{page=n;load();});
    } catch(e) { if(version===listVersion)message(e.message,true); }
    finally {if(version===listVersion)root.removeAttribute('aria-busy');}
  }
  async function searchCandidates() {
    const version=++searchVersion;$('excludedCandidates').innerHTML='<tr><td colspan="2">'+(window.ApexModuleLoading?.localCard('Sales POs',true).outerHTML || 'Loading open Sales POs…')+'</td></tr>';
    try {
      const data=await api(`${base}/candidates?q=${encodeURIComponent(candidateSearch)}&page=${candidatePage}`);if(version!==searchVersion)return;
      candidatePage=data.page;$('excludedCandidates').innerHTML=data.rows.map(r=>`<tr><td class="mono">${esc(r.po_number)}</td><td><button type="button" class="btn btn-secondary btn-small" data-candidate="${esc(r.id)}">Select PO</button></td></tr>`).join('')||'<tr><td colspan="2">No authorized open Sales POs found.</td></tr>';
      pager($('excludedCandidatePager'),data.pages,candidatePage,n=>{candidatePage=n;searchCandidates();});
    }catch(e){if(version===searchVersion)error(e.message);}
  }
  function scope() {return document.querySelector('input[name="excludedScope"]:checked')?.value || '';}
  function updateScope() {
    if(!po)return;const mode=scope();const conversion=Boolean(mode && po.active_scope && mode!==po.active_scope);
    $('excludedConversionWrap').hidden=!conversion;
    $('excludedConversionText').textContent=mode==='PO'?'I confirm: replace the existing specific-line exclusions with an Entire PO exclusion. All current and future applicable lines will be excluded.':'I confirm: replace the Entire PO exclusion with only the checked specific-line exclusions. Other lines will return to normal eligibility.';
    $('excludedScopeHint').textContent=mode==='PO'?'All current and future applicable PO lines will be excluded.':mode==='LINE'?'Only checked lines will be added. Existing specific-line exclusions remain until restored.':'Choose a scope. No exclusion will be saved until you confirm.';
    document.querySelectorAll('[data-exclude-line]').forEach(input=>{input.disabled=mode!=='LINE'; input.checked=mode==='PO'||selected.has(input.dataset.excludeLine);});
    $('excludedLineCount').textContent=mode==='PO'?`${po.lines.length} current open lines · entire PO scope`:`${selected.size} line(s) selected`;
    $('excludedSave').disabled=saving || !mode || (mode==='LINE'&&!selected.size) || (conversion&&!$('excludedConversion').checked);
  }
  async function selectPO(id) {
    const version=++lineVersion; po=null;selected.clear();error('');$('excludedSave').disabled=true;
    document.querySelectorAll('input[name="excludedScope"]').forEach(input=>input.checked=false);
    $('excludedConversion').checked=false;
    try {
      const data=await api(`${base}/${encodeURIComponent(id)}/lines`);if(version!==lineVersion)return;
      po=data;$('excludedStepOne').hidden=true;$('excludedStepTwo').hidden=false;
      $('excludedSelectedPO').textContent=`2. PO ${data.po_number}`;
      $('excludedCurrentScope').textContent=data.active_scope==='PO'?'Current scope: Entire PO Excluded.':data.active_scope==='LINE'?'Current scope: Specific PO Lines Excluded.':'No active exclusions on this PO.';
      const whole=document.querySelector('input[name="excludedScope"][value="PO"]');whole.disabled=!data.can_exclude_entire;
      if(whole.disabled)$('excludedCurrentScope').textContent+=' Your access permits specific-line changes only.';
      $('excludedLineRows').innerHTML=data.lines.map(line=>`<tr><td><input type="checkbox" data-exclude-line="${esc(line.id)}" aria-label="Exclude line ${esc(line.line_number)}" disabled></td><td><strong class="mono">${esc(line.line_number)}</strong><div>${esc(line.item_name)}</div></td><td class="mono">${esc(line.item_code)}<br>${esc(line.nupco_code)}</td><td class="numeric">${esc(line.ordered_qty)}</td><td class="numeric">${esc(line.remaining_qty)}</td><td>${esc(line.schedule_date || '—')}</td><td>${line.excluded?'Already excluded':'Not excluded'}</td></tr>`).join('')||'<tr><td colspan="7">No authorized positive open lines. Nothing can be newly excluded.</td></tr>';
      updateScope(); document.querySelector('input[name="excludedScope"]:not(:disabled)')?.focus();
    }catch(e){if(version===lineVersion)error(e.message);}
  }
  function close() {if(saving)return;++lineVersion;++searchVersion;$('excludedDialog').close();}
  $('excludedSearch').addEventListener('submit',e=>{e.preventDefault();appliedSearch=$('excludedQ').value.trim();page=1;load();});
  $('excludedAdd')?.addEventListener('click',()=>{po=null;selected=new Set();candidatePage=1;candidateSearch='';$('excludedCandidateQ').value='';$('excludedReason').value='';$('excludedStepOne').hidden=false;$('excludedStepTwo').hidden=true;$('excludedSave').disabled=true;error('');++searchVersion;++lineVersion;$('excludedCandidates').replaceChildren();$('excludedCandidatePager').replaceChildren();$('excludedDialog').showModal();$('excludedCandidateQ').focus();});
  window.ApexEnter.bind($('excludedCandidateQ'),()=>{candidateSearch=$('excludedCandidateQ').value.trim();candidatePage=1;searchCandidates();});
  window.ApexEnter.bind($('excludedQ'),()=>$('excludedSearch').requestSubmit());
  $('excludedCandidates').addEventListener('click',e=>{const b=e.target.closest('[data-candidate]');if(b)selectPO(b.dataset.candidate);});
  $('excludedChangePO').addEventListener('click',()=>{++lineVersion;po=null;selected.clear();$('excludedStepTwo').hidden=true;$('excludedStepOne').hidden=false;$('excludedSave').disabled=true;error('');});
  document.querySelectorAll('input[name="excludedScope"]').forEach(input=>input.addEventListener('change',()=>{$('excludedConversion').checked=false;updateScope();}));
  $('excludedConversion').addEventListener('change',updateScope);
  $('excludedLineRows').addEventListener('change',e=>{const id=e.target.dataset.excludeLine;if(!id)return;e.target.checked?selected.add(id):selected.delete(id);updateScope();});
  $('excludedClose').addEventListener('click',close);$('excludedCancel').addEventListener('click',close);
  $('excludedDialog').addEventListener('cancel',e=>{if(saving)e.preventDefault();else{++lineVersion;++searchVersion;}});
  $('excludedDialogForm').addEventListener('submit',async e=>{
    e.preventDefault();if(saving||!po)return;const mode=scope();
    if(!mode||mode==='LINE'&&!selected.size){error('Choose a scope and at least one line for Specific PO Lines.');return;}
    if(po.active_scope&&po.active_scope!==mode&&!$('excludedConversion').checked){error('Confirm the scope conversion.');return;}
    const payload={po_id:po.po_id,scope:mode,line_ids:mode==='LINE'?[...selected]:[],reason:$('excludedReason').value,expected_state:po.state,confirm_conversion:$('excludedConversion').checked};
    saving=true;updateScope();error('');
    // Freeze dialog inputs while saving so the committed scope cannot differ from the visible selection.
    const controls=[...$('excludedDialogForm').querySelectorAll('input,textarea,button')],disabled=controls.map(n=>n.disabled);
    controls.forEach(n=>n.disabled=true);
    try{const data=await post(base,payload);$('excludedDialog').close();page=1;await load();message(data.message+' Existing stock and bookings were not changed.');}
    catch(ex){error(ex.message);}
    finally{saving=false;controls.forEach((n,i)=>n.disabled=disabled[i]);updateScope();}
  });
  $('excludedRows').addEventListener('click',e=>{
    const button=e.target.closest('[data-restore-id],[data-restore-po]');if(!button)return;
    removePath=button.dataset.restoreId?`${base}/${encodeURIComponent(button.dataset.restoreId)}/remove`:`${base}/${encodeURIComponent(button.dataset.restorePo)}/restore-lines`;
    $('excludedRemoveText').textContent=`Restore ${button.dataset.restoreLabel}? Normal open-order, stock and coverage checks will still apply. No booking will be created.`;
    $('excludedRemoveError').hidden=true;$('excludedRemoveDialog').showModal();
  });
  $('excludedRemoveCancel').addEventListener('click',()=>$('excludedRemoveDialog').close());
  $('excludedRemoveConfirm').addEventListener('click',async()=>{if(!removePath)return;const button=$('excludedRemoveConfirm');button.disabled=true;
    try{const data=await post(removePath);$('excludedRemoveDialog').close();removePath=null;await load();message(data.message);}
    catch(e){$('excludedRemoveError').textContent=e.message;$('excludedRemoveError').hidden=false;}
    finally{button.disabled=false;}
  });
  load();
})();
